import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';

interface Task {
  id: string;
  title: string;
  completed: boolean;
  created_at: string;
}

type ConnectionState = 'connecting' | 'open' | 'closed';

interface TaskEvent {
  type: 'snapshot' | 'task.created' | 'task.updated' | 'pong';
  data: Task | Task[] | null;
  event_id: string;
  sent_at: string;
}

@Component({
  selector: 'app-realtime-tasks',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <main class="container py-4">
      <div class="d-flex justify-content-between align-items-center mb-3">
        <h1 class="h3 mb-0">Zadania czasu rzeczywistego</h1>
        <span class="badge" [class.text-bg-success]="state() === 'open'"
              [class.text-bg-warning]="state() === 'connecting'"
              [class.text-bg-secondary]="state() === 'closed'">
          {{ state() }}
        </span>
      </div>

      <form class="input-group mb-4" (ngSubmit)="addTask()">
        <label class="visually-hidden" for="title">Nowe zadanie</label>
        <input id="title" name="title" class="form-control"
               [(ngModel)]="title" placeholder="Treść zadania" required>
        <button class="btn btn-primary" [disabled]="!title.trim()">
          Dodaj przez REST
        </button>
      </form>

      @if (tasks().length === 0) {
        <div class="alert alert-info">Brak zadań. Otwórz drugą kartę i dodaj pierwsze.</div>
      } @else {
        <div class="list-group">
          @for (task of tasks(); track task.id) {
            <button type="button"
                    class="list-group-item list-group-item-action d-flex gap-3"
                    (click)="toggle(task)">
              <span aria-hidden="true">{{ task.completed ? '✓' : '○' }}</span>
              <span [class.text-decoration-line-through]="task.completed">
                {{ task.title }}
              </span>
            </button>
          }
        </div>
      }
    </main>
  `,
})
export class WebSocketDemo {
  private readonly http = inject(HttpClient);
  private readonly destroyRef = inject(DestroyRef);
  private readonly apiUrl = 'http://localhost:8000';
  private socket?: WebSocket;
  private reconnectTimer?: ReturnType<typeof setTimeout>;

  readonly tasks = signal<Task[]>([]);
  readonly state = signal<ConnectionState>('connecting');
  title = '';

  constructor() {
    this.loadSnapshot();
    this.connect();
    this.destroyRef.onDestroy(() => {
      clearTimeout(this.reconnectTimer);
      this.socket?.close(1000, 'component destroyed');
    });
  }

  addTask(): void {
    const title = this.title.trim();
    if (!title) return;

    this.http.post<Task>(`${this.apiUrl}/tasks`, { title })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(() => this.title = '');
  }

  toggle(task: Task): void {
    this.http.post<Task>(`${this.apiUrl}/tasks/${task.id}/toggle`, {})
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe();
  }

  private loadSnapshot(): void {
    this.http.get<Task[]>(`${this.apiUrl}/tasks`)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(tasks => this.tasks.set(tasks));
  }

  private connect(): void {
    this.state.set('connecting');
    this.socket = new WebSocket('ws://localhost:8000/ws/tasks');

    this.socket.onopen = () => this.state.set('open');
    this.socket.onmessage = ({ data }) => {
      const event = JSON.parse(data) as TaskEvent;
      this.apply(event);
    };
    this.socket.onerror = () => this.socket?.close();
    this.socket.onclose = () => {
      this.state.set('closed');
      this.reconnectTimer = setTimeout(() => this.connect(), 2000);
    };
  }

  private apply(event: TaskEvent): void {
    if (event.type === 'snapshot' && Array.isArray(event.data)) {
      this.tasks.set(event.data);
      return;
    }

    if ((event.type === 'task.created' || event.type === 'task.updated')
        && event.data && !Array.isArray(event.data)) {
      const task = event.data as Task;
      this.tasks.update(tasks => {
        const index = tasks.findIndex(task => task.id === task.id);
        if (index < 0) return [...tasks, event.data as Task];
        return tasks.map(task => task.id === task.id ? event.data as Task : task);
      });
    }
  }
}
