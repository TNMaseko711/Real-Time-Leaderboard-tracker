from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr, Field
from redis import Redis

JWT_SECRET = "replace-me"
JWT_ALGORITHM = "HS256"
JWT_EXPIRES_MINUTES = 60

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

app = FastAPI(title="Real-Time Leaderboard Tracker")

redis_client = Redis(host="localhost", port=6379, decode_responses=True)


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    display_name: str = Field(min_length=2, max_length=50)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ScoreSubmitRequest(BaseModel):
    game_id: str = Field(min_length=2, max_length=50)
    score: int = Field(ge=0)


class LeaderboardEntry(BaseModel):
    user_id: str
    display_name: str
    score: int
    rank: int


def _hash_password(password: str) -> str:
    return pwd_context.hash(password)


def _verify_password(password: str, hashed_password: str) -> bool:
    return pwd_context.verify(password, hashed_password)


def _create_token(user_id: str) -> str:
    expiry = datetime.now(timezone.utc) + timedelta(minutes=JWT_EXPIRES_MINUTES)
    payload = {"sub": user_id, "exp": expiry}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def _get_user_id_by_email(email: str) -> Optional[str]:
    return redis_client.hget("users:by_email", email)


def _get_user(user_id: str) -> Optional[dict]:
    data = redis_client.hgetall(f"users:{user_id}")
    return data or None


def _require_user(token: str = Depends(oauth2_scheme)) -> dict:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user = _get_user(user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


@app.post("/auth/register", response_model=AuthResponse)
def register(request: RegisterRequest) -> AuthResponse:
    existing = _get_user_id_by_email(request.email)
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user_id = str(uuid4())
    user_key = f"users:{user_id}"

    redis_client.hset(user_key, mapping={
        "user_id": user_id,
        "email": request.email,
        "display_name": request.display_name,
        "password_hash": _hash_password(request.password),
    })
    redis_client.hset("users:by_email", request.email, user_id)

    token = _create_token(user_id)
    return AuthResponse(access_token=token)


@app.post("/auth/login", response_model=AuthResponse)
def login(request: LoginRequest) -> AuthResponse:
    user_id = _get_user_id_by_email(request.email)
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    user = _get_user(user_id)
    if not user or not _verify_password(request.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    token = _create_token(user_id)
    return AuthResponse(access_token=token)


@app.post("/scores/submit", response_model=LeaderboardEntry)
def submit_score(request: ScoreSubmitRequest, user: dict = Depends(_require_user)) -> LeaderboardEntry:
    user_id = user["user_id"]
    display_name = user["display_name"]
    game_key = f"leaderboard:{request.game_id}"

    redis_client.zadd(game_key, {user_id: request.score})
    redis_client.zadd("leaderboard:global", {user_id: request.score})

    redis_client.xadd(
        "scores:history",
        {
            "user_id": user_id,
            "display_name": display_name,
            "game_id": request.game_id,
            "score": str(request.score),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )

    rank = redis_client.zrevrank("leaderboard:global", user_id)
    if rank is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Rank not available")

    return LeaderboardEntry(
        user_id=user_id,
        display_name=display_name,
        score=request.score,
        rank=rank + 1,
    )


@app.get("/leaderboard/global", response_model=list[LeaderboardEntry])
def global_leaderboard(limit: int = 10) -> list[LeaderboardEntry]:
    entries = redis_client.zrevrange("leaderboard:global", 0, limit - 1, withscores=True)
    response: list[LeaderboardEntry] = []

    for index, (user_id, score) in enumerate(entries, start=1):
        user = _get_user(user_id)
        display_name = user["display_name"] if user else "Unknown"
        response.append(
            LeaderboardEntry(
                user_id=user_id,
                display_name=display_name,
                score=int(score),
                rank=index,
            )
        )

    return response


@app.get("/leaderboard/rank/{user_id}", response_model=LeaderboardEntry)
def user_rank(user_id: str) -> LeaderboardEntry:
    score = redis_client.zscore("leaderboard:global", user_id)
    if score is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not ranked")

    rank = redis_client.zrevrank("leaderboard:global", user_id)
    user = _get_user(user_id) or {"display_name": "Unknown"}

    return LeaderboardEntry(
        user_id=user_id,
        display_name=user["display_name"],
        score=int(score),
        rank=(rank + 1) if rank is not None else 0,
    )


@app.get("/reports/top-players", response_model=list[LeaderboardEntry])
def top_players_report(
    game_id: str,
    start: datetime,
    end: datetime,
    limit: int = 10,
) -> list[LeaderboardEntry]:
    if start >= end:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid time range")

    start_ms = int(start.replace(tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = int(end.replace(tzinfo=timezone.utc).timestamp() * 1000)
    stream_start = f"{start_ms}-0"
    stream_end = f"{end_ms}-0"

    events = redis_client.xrange("scores:history", min=stream_start, max=stream_end)
    if not events:
        return []

    best_scores: dict[str, int] = {}
    for _event_id, data in events:
        if data.get("game_id") != game_id:
            continue
        user_id = data.get("user_id")
        if not user_id:
            continue
        score = int(data.get("score", 0))
        current_best = best_scores.get(user_id, 0)
        if score > current_best:
            best_scores[user_id] = score

    sorted_scores = sorted(best_scores.items(), key=lambda item: item[1], reverse=True)[:limit]
    response: list[LeaderboardEntry] = []

    for index, (user_id, score) in enumerate(sorted_scores, start=1):
        user = _get_user(user_id)
        display_name = user["display_name"] if user else "Unknown"
        response.append(
            LeaderboardEntry(
                user_id=user_id,
                display_name=display_name,
                score=score,
                rank=index,
            )
        )

    return response
