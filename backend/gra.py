"""Papier-kamien-nozyce przez WebSocket i FastAPI.

Uruchomienie:
    python -m venv .venv
    source .venv/bin/activate
    pip install "fastapi[standard]"
    fastapi dev gra.py

Klient laczy sie z:
    ws://localhost:8000/ws/games/{room_id}?player_id=...&name=...

Uwaga: stan jest przechowywany w pamieci jednego procesu. To wersja demonstracyjna.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect, WebSocketException, status
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Rock Paper Scissors WebSocket Demo", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:4200"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class Move(StrEnum):
    ROCK = "rock"
    PAPER = "paper"
    SCISSORS = "scissors"


class Phase(StrEnum):
    WAITING = "waiting"
    PLAYING = "playing"
    ROUND_FINISHED = "round_finished"
    REMATCH_VOTE = "rematch_vote"
    FINISHED = "finished"


@dataclass
class Player:
    id: str
    name: str
    websocket: WebSocket
    move: Move | None = None
    wants_rematch: bool | None = None


@dataclass
class GameRoom:
    id: str
    players: dict[str, Player] = field(default_factory=dict)
    phase: Phase = Phase.WAITING
    round_number: int = 0
    round_result: dict[str, Any] | None = None

    def public_state(self, viewer_id: str) -> dict[str, Any]:
        """Stan bez ujawniania ruchu przeciwnika przed rozstrzygnieciem."""
        reveal_moves = self.phase in {
            Phase.ROUND_FINISHED,
            Phase.REMATCH_VOTE,
            Phase.FINISHED,
        }
        return {
            "room_id": self.id,
            "phase": self.phase,
            "round_number": self.round_number,
            "viewer_id": viewer_id,
            "players": [
                {
                    "id": player.id,
                    "name": player.name,
                    "connected": True,
                    "has_moved": player.move is not None,
                    "move": player.move if reveal_moves else None,
                    "wants_rematch": player.wants_rematch,
                }
                for player in self.players.values()
            ],
            "result": self.round_result,
        }


class GameManager:
    def __init__(self) -> None:
        self.rooms: dict[str, GameRoom] = {}

    async def join(
        self,
        room_id: str,
        player_id: str,
        name: str,
        websocket: WebSocket,
    ) -> GameRoom:
        room = self.rooms.setdefault(room_id, GameRoom(id=room_id))

        if room.phase == Phase.FINISHED:
            raise WebSocketException(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="Ta rozgrywka zostala zakonczona.",
            )

        await websocket.accept()

        existing = room.players.get(player_id)
        if existing is not None:
            # Pozwala odtworzyc polaczenie tego samego gracza.
            existing.websocket = websocket
            existing.name = name
        elif len(room.players) >= 2:
            raise WebSocketException(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="Pokoj ma juz dwoch graczy.",
            )
        else:
            room.players[player_id] = Player(
                id=player_id,
                name=name,
                websocket=websocket,
            )

        if len(room.players) == 2 and room.phase == Phase.WAITING:
            self._start_round(room)

        await self.broadcast_state(room)
        return room

    async def disconnect(self, room: GameRoom, player_id: str) -> None:
        player = room.players.pop(player_id, None)
        if player is None:
            return

        if room.players:
            room.phase = Phase.FINISHED
            room.round_result = {
                "kind": "opponent_disconnected",
                "message": f"{player.name} opuscil rozgrywke.",
            }
            await self.broadcast_state(room)
        else:
            self.rooms.pop(room.id, None)

    async def handle_message(
        self,
        room: GameRoom,
        player_id: str,
        message: dict[str, Any],
    ) -> None:
        message_type = message.get("type")

        if message_type == "move":
            await self._receive_move(room, player_id, message.get("move"))
        elif message_type == "rematch":
            await self._receive_rematch_vote(
                room,
                player_id,
                message.get("accept"),
            )
        elif message_type == "ping":
            await self.send_to_player(room, player_id, {"type": "pong"})
        else:
            await self.send_error(room, player_id, "Nieznany typ wiadomosci.")

    async def _receive_move(
        self,
        room: GameRoom,
        player_id: str,
        raw_move: Any,
    ) -> None:
        if room.phase != Phase.PLAYING:
            await self.send_error(room, player_id, "Ruch nie jest teraz dozwolony.")
            return

        try:
            move = Move(raw_move)
        except (ValueError, TypeError):
            await self.send_error(room, player_id, "Niepoprawny ruch.")
            return

        player = room.players[player_id]
        if player.move is not None:
            await self.send_error(room, player_id, "Ruch zostal juz wybrany.")
            return

        player.move = move

        if len(room.players) == 2 and all(p.move is not None for p in room.players.values()):
            self._finish_round(room)
        await self.broadcast_state(room)

    async def _receive_rematch_vote(
        self,
        room: GameRoom,
        player_id: str,
        accept: Any,
    ) -> None:
        if room.phase not in {Phase.ROUND_FINISHED, Phase.REMATCH_VOTE}:
            await self.send_error(room, player_id, "Glosowanie nie jest teraz dozwolone.")
            return
        if not isinstance(accept, bool):
            await self.send_error(room, player_id, "Pole accept musi byc wartoscia logiczna.")
            return

        room.phase = Phase.REMATCH_VOTE
        room.players[player_id].wants_rematch = accept

        votes = [player.wants_rematch for player in room.players.values()]
        if False in votes:
            declining = next(
                player.name
                for player in room.players.values()
                if player.wants_rematch is False
            )
            room.phase = Phase.FINISHED
            room.round_result = {
                **(room.round_result or {}),
                "rematch": False,
                "message": f"{declining} nie chce rewanzu. Rozgrywka zakonczona.",
            }
        elif len(votes) == 2 and all(vote is True for vote in votes):
            self._start_round(room)

        await self.broadcast_state(room)

    def _start_round(self, room: GameRoom) -> None:
        room.round_number += 1
        room.phase = Phase.PLAYING
        room.round_result = None
        for player in room.players.values():
            player.move = None
            player.wants_rematch = None

    def _finish_round(self, room: GameRoom) -> None:
        first, second = list(room.players.values())
        assert first.move is not None and second.move is not None

        if first.move == second.move:
            winner_id = None
            message = "Remis."
        elif self._beats(first.move, second.move):
            winner_id = first.id
            message = f"Wygrywa {first.name}."
        else:
            winner_id = second.id
            message = f"Wygrywa {second.name}."

        room.phase = Phase.ROUND_FINISHED
        room.round_result = {
            "kind": "round_result",
            "winner_id": winner_id,
            "message": message,
            "moves": {
                first.id: first.move,
                second.id: second.move,
            },
        }

    @staticmethod
    def _beats(left: Move, right: Move) -> bool:
        return (left, right) in {
            (Move.ROCK, Move.SCISSORS),
            (Move.SCISSORS, Move.PAPER),
            (Move.PAPER, Move.ROCK),
        }

    async def send_error(self, room: GameRoom, player_id: str, message: str) -> None:
        await self.send_to_player(
            room,
            player_id,
            {"type": "error", "message": message},
        )

    async def send_to_player(
        self,
        room: GameRoom,
        player_id: str,
        payload: dict[str, Any],
    ) -> None:
        player = room.players.get(player_id)
        if player is not None:
            await player.websocket.send_json(payload)

    async def broadcast_state(self, room: GameRoom) -> None:
        stale: list[str] = []
        for player_id, player in tuple(room.players.items()):
            try:
                await player.websocket.send_json(
                    {
                        "type": "state",
                        "state": room.public_state(player_id),
                    }
                )
            except Exception:
                stale.append(player_id)
        for player_id in stale:
            room.players.pop(player_id, None)


manager = GameManager()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws/games/{room_id}")
async def game_socket(
    websocket: WebSocket,
    room_id: str,
    player_id: str = Query(min_length=1, max_length=80),
    name: str = Query(min_length=1, max_length=40),
) -> None:
    room: GameRoom | None = None
    try:
        room = await manager.join(room_id, player_id, name, websocket)
        while True:
            message = await websocket.receive_json()
            await manager.handle_message(room, player_id, message)
    except WebSocketDisconnect:
        if room is not None:
            await manager.disconnect(room, player_id)
    except WebSocketException as exc:
        await websocket.close(code=exc.code, reason=exc.reason)
    except Exception:
        if room is not None:
            await manager.disconnect(room, player_id)
        await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
