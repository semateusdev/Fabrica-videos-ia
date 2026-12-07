import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, retry, timer } from 'rxjs';
import { webSocket } from 'rxjs/webSocket';
import { Artifact, Channel, ChannelDraft, ChannelModelOption, ChannelTemplate, Details, Job, JobEvent, Project, Services, StrategyCapability } from './models';

export type ChannelAssetKind = 'covers'|'references'|'watermarks'|'sounds';

@Injectable({providedIn:'root'})
export class Api {
  private http = inject(HttpClient);
  readonly base = 'http://127.0.0.1:8765/api';
  health() { return this.http.get<{status:string}>(`${this.base}/health`); }
  services() { return this.http.get<Services>(`${this.base}/services`); }
  channels() { return this.http.get<Channel[]>(`${this.base}/channels`); }
  channel(id:string) { return this.http.get<Channel>(`${this.base}/channels/${encodeURIComponent(id)}`); }
  channelTemplates() { return this.http.get<ChannelTemplate[]>(`${this.base}/channel-templates`); }
  productionStrategies() { return this.http.get<StrategyCapability[]>(`${this.base}/production-strategies`); }
  channelAssets(kind:ChannelAssetKind, after?:string) { return this.http.get<{items:string[];next_cursor:string|null}>(`${this.base}/channel-assets/${kind}`, {params:after?{after}: {}}); }
  channelModels() { return this.http.get<{models:ChannelModelOption[]}>(`${this.base}/llm-options`); }
  uploadCover(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/covers`, file, {headers:{'Content-Type':file.type}}); }
  uploadReference(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/references`, file, {headers:{'Content-Type':file.type}}); }
  uploadWatermark(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/watermarks`, file, {headers:{'Content-Type':file.type}}); }
  uploadSound(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/sounds`, file, {headers:{'Content-Type':file.type||'application/octet-stream'}}); }
  cover(id:string) { return `${this.base}/channel-assets/covers/${encodeURIComponent(id)}`; }
  reference(id:string) { return `${this.base}/channel-assets/references/${encodeURIComponent(id)}`; }
  watermark(id:string) { return `${this.base}/channel-assets/watermarks/${encodeURIComponent(id)}`; }
  sound(id:string) { return `${this.base}/channel-assets/sounds/${encodeURIComponent(id)}`; }
  createChannel(id:string, draft:ChannelDraft) { return this.http.post<Channel>(`${this.base}/channels`, {...draft,id}); }
  validateNewChannel(id:string, draft:ChannelDraft) { return this.http.post<{valid:boolean}>(`${this.base}/channels/validate`, {...draft,id}); }
  validateChannel(id:string, revision:number, draft:ChannelDraft) { return this.http.post<{valid:boolean}>(`${this.base}/channels/${encodeURIComponent(id)}/validate`, {...draft,revision}); }
  updateChannel(id:string, revision:number, draft:ChannelDraft) { return this.http.put<Channel>(`${this.base}/channels/${encodeURIComponent(id)}`, {...draft,revision}); }
  duplicateChannel(id:string, newId:string, name:string) { return this.http.post<Channel>(`${this.base}/channels/${encodeURIComponent(id)}/duplicate`, {id:newId,name}); }
  archiveChannel(id:string, revision:number, archive:boolean) { return this.http.post<Channel>(`${this.base}/channels/${encodeURIComponent(id)}/${archive?'archive':'restore'}`, {revision}); }
  projects() { return this.http.get<Project[]>(`${this.base}/projects`); }
  details(channel:string, project:string) { return this.http.get<Details>(`${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}`); }
  artifacts(channel:string, project:string) { return this.http.get<Artifact[]>(`${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}/artifacts`); }
  media(channel:string, project:string, path:string) { return `${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}/media/${path.split('/').map(encodeURIComponent).join('/')}`; }
  jobs() { return this.http.get<Job[]>(`${this.base}/jobs`); }
  job(id:string) { return this.http.get<Job>(`${this.base}/jobs/${id}`); }
  diagnosis(id:string) { return this.http.get<{diagnosis:{code:string;scene_id:number}|null}>(`${this.base}/jobs/${id}/diagnosis`); }
  prepareSceneRetry(id:string, scene_id:number) { return this.http.post<{prepared:boolean;scene_id:number}>(`${this.base}/jobs/${id}/prepare-scene-retry`, {scene_id,output_absent:true}); }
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
