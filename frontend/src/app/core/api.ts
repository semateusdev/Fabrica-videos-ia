import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, retry, timer } from 'rxjs';
import { webSocket } from 'rxjs/webSocket';
import { Artifact, Channel, Details, Job, JobEvent, Project, Services } from './models';

@Injectable({providedIn:'root'})
export class Api {
  private http = inject(HttpClient);
  readonly base = 'http://127.0.0.1:8765/api';
  health() { return this.http.get<{status:string}>(`${this.base}/health`); }
  services() { return this.http.get<Services>(`${this.base}/services`); }
  channels() { return this.http.get<Channel[]>(`${this.base}/channels`); }
  channel(id:string) { return this.http.get<Channel>(`${this.base}/channels/${encodeURIComponent(id)}`); }
  projects() { return this.http.get<Project[]>(`${this.base}/projects`); }
  details(channel:string, project:string) { return this.http.get<Details>(`${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}`); }
  artifacts(channel:string, project:string) { return this.http.get<Artifact[]>(`${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}/artifacts`); }
  media(channel:string, project:string, path:string) { return `${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}/media/${path.split('/').map(encodeURIComponent).join('/')}`; }
  jobs() { return this.http.get<Job[]>(`${this.base}/jobs`); }
  job(id:string) { return this.http.get<Job>(`${this.base}/jobs/${id}`); }
  submit(kind:string, body:object) { return this.http.post<Job>(`${this.base}/jobs/${kind}`, body); }
  action(id:string, action:string) { return this.http.post<Job>(`${this.base}/jobs/${id}/${action}`, {}); }
  usage() { return this.http.get<{states:{state:string;calls:number;amount_usd:number}[]}>(`${this.base}/usage`); }
  providers() { return this.http.get<{mode:string;providers:{name:string;model:string|null;reasoning_effort:string|null}[]}>(`${this.base}/providers`); }
  events(id:string): Observable<JobEvent> {
    let cursor = 0;
    return new Observable<JobEvent>(subscriber => {
      let stopped = false; let socket: ReturnType<typeof webSocket<JobEvent>> | undefined; let reconnect: ReturnType<typeof setTimeout>;
      const connect = () => {
        socket = webSocket<JobEvent>(`ws://127.0.0.1:8765/api/jobs/${id}/events?after_id=${cursor}`);
        socket.subscribe({next:event => { if (event.id) cursor = Math.max(cursor,event.id); subscriber.next(event); }, error:() => { if(!stopped) reconnect=setTimeout(connect,3000); }, complete:() => { if(!stopped) reconnect=setTimeout(connect,3000); }});
      };
      connect(); return () => { stopped=true; clearTimeout(reconnect); socket?.complete(); };
    });
  }
}
