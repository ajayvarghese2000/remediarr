import asyncio

# Keep the client settings fixed while processing a report or import.
lock = asyncio.Lock()
