# Real-Time Leaderboard Tracker

A FastAPI + Redis service that powers real-time leaderboards for games or activities. It supports:

- User registration and login with JWT authentication
- Score submission per game/activity
- Global leaderboard and per-user rank lookup
- Top players reporting for a time range
- Score history tracking

## Architecture Overview

- **Redis Sorted Sets** store per-game leaderboards and the global leaderboard.
- **Redis Hashes** store user profiles.
- **Redis Streams** store score history for reporting and auditing.

## Redis Keys

| Key Pattern | Type | Purpose |
| --- | --- | --- |
| `users:{user_id}` | Hash | User profile data |
| `users:by_email` | Hash | Email → user ID mapping |
| `leaderboard:global` | ZSET | Global leaderboard across all games |
| `leaderboard:{game_id}` | ZSET | Per-game leaderboard |
| `scores:history` | Stream | Score history events |

## API Endpoints

### Auth
- `POST /auth/register` – Create an account.
- `POST /auth/login` – Get a JWT access token.

### Scores
- `POST /scores/submit` – Submit a score for a game.

### Leaderboards
- `GET /leaderboard/global?limit=10` – Global top N leaderboard.
- `GET /leaderboard/rank/{user_id}` – Rank and score for a user.

### Reports
- `GET /reports/top-players?game_id=...&start=...&end=...&limit=10` – Top players for a time range.

## Getting Started

1. Start Redis:
   ```bash
   docker run --name leaderboard-redis -p 6379:6379 redis:7-alpine
   ```
2. Install dependencies:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Run the API:
   ```bash
   uvicorn app.main:app --reload
   ```

## Example Score Submission

```bash
curl -X POST http://localhost:8000/scores/submit \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"game_id": "space-race", "score": 1250}'
```

## Notes

- This is an illustrative implementation intended for a real-time leaderboard service.
- Replace the JWT secret in production and configure Redis authentication as needed.
