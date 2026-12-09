import { CommonModule } from '@angular/common';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

type Move = 'rock' | 'paper' | 'scissors';
type Phase = 'waiting' | 'playing' | 'round_finished' | 'rematch_vote' | 'finished';
type ConnectionState = 'disconnected' | 'connecting' | 'connected';

interface PlayerState {
  id: string;
  name: string;
  connected: boolean;
  has_moved: boolean;
  move: Move | null;
  wants_rematch: boolean | null;
}

interface RoundResult {
  kind: string;
  winner_id?: string | null;
  message: string;
  moves?: Record<string, Move>;
  rematch?: boolean;
}

interface GameState {
  room_id: string;
  phase: Phase;
  round_number: number;
  viewer_id: string;
  players: PlayerState[];
  result: RoundResult | null;
}

interface StateMessage {
  type: 'state';
  state: GameState;
}

interface ErrorMessage {
  type: 'error';
  message: string;
}

@Component({
  selector: 'app-rock-paper-scissors',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: 'rockpaperscissors.component.html'
})
export class RockPaperScissorsComponent {
  private readonly destroyRef = inject(DestroyRef);
  private socket?: WebSocket;

  readonly connection = signal<ConnectionState>('disconnected');
  readonly state = signal<GameState | null>(null);
  readonly error = signal<string | null>(null);

  roomId = signal('demo');
  playerName = signal('');
  readonly playerId = this.getOrCreatePlayerId();

  readonly canConnect = computed(() =>
    this.roomId().trim().length > 0 && this.playerName().trim().length > 0
  );

  readonly me = computed(() => {
    const game = this.state();
    return game?.players.find(player => player.id === game.viewer_id) ?? null;
  });

  readonly hasMoved = computed(() => this.me()?.has_moved ?? false);
  readonly myRematchVote = computed(() => this.me()?.wants_rematch ?? null);
  readonly phaseText = computed(() => {
    const game = this.state();
    if (!game) return '';
    switch (game.phase) {
      case 'waiting': return 'Czekamy na drugiego gracza.';
      case 'playing': return this.hasMoved()
        ? 'Ruch zapisany. Czekamy na przeciwnika.'
        : 'Wybierz papier, kamień albo nożyce.';
      case 'round_finished': return 'Runda zakończona.';
      case 'rematch_vote': return 'Czekamy na decyzje o rewanżu.';
      case 'finished': return 'Rozgrywka zakończona.';
    }
  });

  constructor() {
    this.destroyRef.onDestroy(() => this.socket?.close(1000, 'component destroyed'));
  }

  connect(): void {
    if (!this.canConnect()) return;
    this.error.set(null);
    this.connection.set('connecting');

    const room = encodeURIComponent(this.roomId().trim());
    const player = encodeURIComponent(this.playerId);
    const name = encodeURIComponent(this.playerName().trim());
    this.socket = new WebSocket(
      `ws://localhost:8000/ws/games/${room}?player_id=${player}&name=${name}`
    );

    this.socket.onopen = () => this.connection.set('connected');
    this.socket.onmessage = event => this.handleMessage(JSON.parse(event.data));
    this.socket.onerror = () => this.error.set('Błąd połączenia WebSocket.');
    this.socket.onclose = event => {
      this.connection.set('disconnected');
      if (event.code !== 1000) {
        this.error.set(event.reason || `Połączenie zamknięte: ${event.code}`);
      }
    };
  }

  play(move: Move): void {
    this.send({ type: 'move', move });
  }

  voteRematch(accept: boolean): void {
    this.send({ type: 'rematch', accept });
  }

  leave(): void {
    this.socket?.close(1000, 'player finished');
    this.state.set(null);
  }

  moveLabel(move: Move): string {
    return ({ rock: 'Kamień', paper: 'Papier', scissors: 'Nożyce' })[move];
  }

  private send(message: object): void {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(message));
    }
  }

  private handleMessage(message: StateMessage | ErrorMessage | { type: 'pong' }): void {
    if (message.type === 'state') {
      this.state.set(message.state);
      this.error.set(null);
    } else if (message.type === 'error') {
      this.error.set(message.message);
    }
  }

  private getOrCreatePlayerId(): string {
    const key = 'rps-player-id';
    const stored = sessionStorage.getItem(key);
    if (stored) return stored;
    const generated = crypto.randomUUID();
    sessionStorage.setItem(key, generated);
    return generated;
  }
}
