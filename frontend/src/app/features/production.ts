import { Component, computed, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { RouterLink } from '@angular/router';
import { Subscription, timeout } from 'rxjs';
import { Api, RecoverySummary } from '../core/api';
import { FactoryStore } from '../core/store';
import { Details, Job, JobEvent, Scene } from '../core/models';
import { formatDuration } from '../core/format';
import { IconComponent } from '../shared/icon';
@Component({standalone:true,imports:[DatePipe,RouterLink,IconComponent],template:`
<div class="feature production-page">
  <div class="feature-header production-head">
    <div>
      <span class="eyebrow">SEGUIMIENTO EN TIEMPO REAL</span>
      <h1>Producción</h1>
      <p>Cola local, tiempos por escena y trazabilidad de cada trabajo.</p>
    </div>
    <div class="header-actions">
      <div class="header-stat"><span>Activos</span><strong>{{activeCount()}}</strong></div>
      <div class="header-stat"><span>Completados</span><strong>{{completedCount()}}</strong></div>
      <button class="subtle-button" (click)="store.refreshJobs()"><vf-icon name="refresh"/> Actualizar</button>
    </div>
  </div>

  <div class="production-layout">
    <section class="panel job-list">
      <div class="panel-title"><h2>Trabajos</h2><span>{{store.jobs().length}} en el historial</span></div>
      @for(j of store.jobs();track j.id){
        <button class="job-row" [class.active]="selected()?.id===j.id" [style.--job-index]="$index" (click)="select(j)">
          <span class="job-icon"><vf-icon name="film"/></span>
          <span class="job-main">
            <strong>{{j.project}}</strong>
            <small>{{j.channel}} · {{kind(j.kind)}} · {{j.created_at | date:'short'}}</small>
            <span class="job-meta"><i class="job-dot" [attr.data-state]="j.state"></i>{{label(j.state)}} · {{elapsed(j)}}</span>
          </span>
          <span class="status-label" [attr.data-state]="j.state">{{label(j.state)}}</span>
        </button>
      }@empty{<div class="empty">Todavía no hay trabajos de producción.</div>}
    </section>

    <section class="panel job-detail">
      @if(selected();as j){
        <div class="panel-title detail-title">
          <div><span class="eyebrow">DETALLES DEL TRABAJO</span><h2>{{j.project}}</h2><p>{{kind(j.kind)}} · {{j.channel}}</p></div>
          <span class="status-label" [attr.data-state]="current()?.state||j.state">{{label(current()?.state||j.state)}}</span>
        </div>

        <div class="detail-summary">
          <div><span>Inicio</span><strong>{{j.created_at | date:'medium'}}</strong></div>
          <div><span>Actualizado</span><strong>{{(current()?.updated_at||j.updated_at) | date:'medium'}}</strong></div>
          <div><span>Duración del trabajo</span><strong>{{elapsed(j)}}</strong></div>
          <div><span>Escenas con tiempo</span><strong>{{timedSceneCount()}} / {{sceneCount()}}</strong></div>
        </div>

        @if(hasIncident()){
          <section class="error-panel" [attr.data-state]="current()?.state||j.state" role="region" aria-label="Errores y recuperación">
            <div class="panel-title error-head">
              <div>
                <span class="eyebrow">INCIDENCIAS</span>
                <h3>Errores y recuperación</h3>
                <p class="muted-note">Causas registradas, escenas afectadas y archivos de recuperación del proyecto.</p>
              </div>
              <span class="error-count">{{incidentCount()}} {{incidentCount()===1?'señal':'señales'}}</span>
            </div>
            <div class="error-grid">
              @if(current()?.error || errorEvents().length){
                <article class="error-card error-card-primary">
                  <span>Error de producción</span>
                  <strong>{{errorMessage(current()?.error) || eventText(errorEvents()[0])}}</strong>
                  <small>{{(current()?.updated_at||j.updated_at) | date:'medium'}}</small>
                </article>
              }
              @if(diagnosis();as d){
                <article class="error-card error-card-warning">
                  <span>Diagnóstico de escena</span>
                  <strong>Escena {{d.scene_id}}: resultado no localizado</strong>
                  <small>ComfyUI no encontró el intento anterior. Revisa su carpeta de salida antes de generar otra vez.</small>
                </article>
              }
              @if(recovery()?.audio;as a){
                <article class="error-card error-card-warning">
                  <span>Archivo de recuperación</span>
                  <strong>{{recoveryLabel(a.status)}}</strong>
                  <small>audio/recovery.json@if(a.scene_id){ · Escena {{a.scene_id}}}@if(a.duration!=null){ · Narración {{seconds(a.duration)}}}@if(a.available!=null){ · Disponible {{seconds(a.available)}}}</small>
                </article>
              }
              @if(failedScenes().length){
                <article class="error-card">
                  <span>Escenas afectadas</span>
                  <strong>{{failedScenes().length}}</strong>
                  <div class="failed-scene-list">@for(s of failedScenes();track s.id){<small>Escena {{s.id}} · {{sceneLabel(s.status)}}</small>}</div>
                </article>
              }
              @if(errorEvents().length){
                <article class="error-card">
                  <span>Eventos de error</span>
                  <strong>{{errorEvents().length}}</strong>
                  <div class="failed-scene-list">@for(e of errorEvents();track $index){<small>{{e.created_at | date:'shortTime'}} · {{eventText(e)}}</small>}</div>
                </article>
              }
              @if(!current()?.error && !errorEvents().length && !diagnosis() && !recovery()?.audio && !failedScenes().length){
                <article class="error-card">
                  <span>Estado del trabajo</span>
                  <strong>{{label(current()?.state||j.state)}}</strong>
                  <small>No hay un detalle adicional registrado. Abre el proyecto para revisar sus archivos.</small>
                </article>
              }
            </div>
            @if(recovery()?.delivery_manifest || recovery()?.recovery_backups || recovery()?.research_report){
              <p class="recovery-files">Archivos disponibles: @if(recovery()?.delivery_manifest){<code>{{recovery()?.delivery_manifest}}</code>}@if(recovery()?.recovery_backups){<span>{{recovery()?.recovery_backups}} copia(s) en <code>recovery_backups/</code></span>}@if(recovery()?.research_report){<code>{{recovery()?.research_report}}</code>}</p>
            }
            @if(diagnosis();as d){
              <div class="diagnosis-action">
                <label><input type="checkbox" [checked]="confirmed()" (change)="confirmed.set($any($event.target).checked)"> Revisé la salida de ComfyUI y confirmo que el video de esta escena no existe.</label>
                <p class="muted-note">Se conservará el intento anterior. Preparar la escena no inicia la generación.</p>
                <button class="subtle-button" [disabled]="!confirmed() || busy()" (click)="prepare(j,d.scene_id)">{{busy()?'Preparando…':'Preparar nuevo intento'}}</button>
              </div>
            }
          </section>
        }

        <section class="generation-panel">
          <div class="panel-title generation-head">
            <div><h3>Tiempos de generación</h3><p class="muted-note">Cuánto tardó cada video de escena. “Estimado” usa las marcas disponibles del proyecto.</p></div>
            <span class="generation-total">{{duration(details()?.total_generation_seconds)}}</span>
          </div>
          @if(sceneTimings().length){
            <div class="generation-list">
              @for(s of sceneTimings();track s.id){
                <div class="generation-row">
                  <span class="scene-number">{{s.id}}</span>
                  <span class="generation-label"><strong>Escena {{s.id}}</strong><small>{{sceneLabel(s.status)}} · {{duration(s.generation_seconds)}}</small></span>
                  <span class="generation-track" aria-hidden="true"><i [style.width.%]="sceneBar(s)"></i></span>
                  <span class="generation-time">{{duration(s.generation_seconds)}}@if(s.generation_time_estimated){<small>estimado</small>}</span>
                </div>
              }
            </div>
          }@else{
            <p class="muted-note">Este proyecto aún no registra tiempos por escena. Los nuevos videos los guardarán automáticamente.</p>
          }
        </section>

        <div class="actions">
          @if((current()?.state||j.state)==='failed'){<button class="subtle-button" [disabled]="comfyBusy()" (click)="startComfy()">{{comfyBusy()?'Iniciando…':'Iniciar ComfyUI'}}</button>}
          @if(['queued','running'].includes(current()?.state||j.state)){<button class="subtle-button" (click)="action(j.id,'cancel')">Solicitar cancelación</button>}
          @if((current()?.state||j.state)==='cancellation_requested'){<p class="muted-note">Cancelación solicitada; la operación externa puede seguir activa.</p>}
          @if((current()?.state||j.state)==='interrupted'){<button class="subtle-button" (click)="action(j.id,'acknowledge-interruption')">Reconocer interrupción</button><p class="muted-note">La recuperación requiere revisión y una solicitud explícita.</p>}
          @if(['failed','cancelled'].includes(current()?.state||j.state) && !diagnosis()){<button class="subtle-button" (click)="recover(j)">{{j.kind==='new_video'?'Reintentar producci\u00f3n':'Recuperar trabajo'}}</button>}
          <a class="text-link" [routerLink]="['/estudio',j.channel,j.project]">Abrir proyecto <vf-icon name="arrow" [size]="15"/></a>
        </div>
        @if(error()){<p class="form-error" role="alert">{{error()}}</p>}

        <section class="event-panel">
          <div class="panel-title"><h3>Eventos</h3><span>{{events().length}}</span></div>
          <div class="event-list">
            @for(e of events();track $index){
              <div><i class="event-dot"></i><span>{{e.created_at | date:'shortTime'}}</span><strong>{{eventLabel(e.type)}}</strong><small>{{eventText(e)}}</small></div>
            }@empty{<p class="muted-note">Sin eventos disponibles.</p>}
          </div>
        </section>
      }@else{<div class="empty">Selecciona un trabajo para ver sus detalles.</div>}
    </section>
  </div>
</div>`})
export class ProductionComponent {
  api=inject(Api);store=inject(FactoryStore);
  selected=signal<Job|null>(null);current=signal<Job|null>(null);details=signal<Details|null>(null);
  events=signal<JobEvent[]>([]);error=signal('');diagnosis=signal<{code:string;scene_id:number}|null>(null);recovery=signal<RecoverySummary|null>(null);
  confirmed=signal(false);busy=signal(false);comfyBusy=signal(false);private sub?:Subscription;
  activeCount=computed(()=>this.store.jobs().filter(j=>['queued','running','cancellation_requested','interrupted'].includes(j.state)).length);
  completedCount=computed(()=>this.store.jobs().filter(j=>j.state==='completed').length);
  sceneTimings=computed(()=>(this.details()?.scenes||[]).filter(s=>typeof s.generation_seconds==='number'&&(s.generation_seconds??0)>=0));
  timedSceneCount=computed(()=>this.details()?.timed_scene_count ?? this.sceneTimings().length);
  sceneCount=computed(()=>this.details()?.scenes.length ?? 0);
  maxGeneration=computed(()=>Math.max(1,...this.sceneTimings().map(s=>s.generation_seconds||0)));
  errorEvents=computed(()=>this.events().filter(e=>e.type==='error'));
  failedScenes=computed(()=>(this.details()?.scenes||[]).filter(s=>['technical_error','rejected','failed'].includes(s.status||'')));
  incidentCount=computed(()=>[!!this.current()?.error,!!this.diagnosis(),!!this.recovery()?.audio,this.failedScenes().length>0,this.errorEvents().length>0].filter(Boolean).length);
  hasIncident=computed(()=>this.incidentCount()>0||['failed','cancelled','interrupted'].includes(this.current()?.state||this.selected()?.state||''));
  select(j:Job){this.sub?.unsubscribe();this.selected.set(j);this.current.set(j);this.events.set([]);this.details.set(null);this.diagnosis.set(null);this.recovery.set(null);this.confirmed.set(false);this.loadDetails(j);this.loadDiagnosis(j);this.api.job(j.id).subscribe({next:x=>this.current.set(x)});this.sub=this.api.events(j.id).subscribe(e=>{if(e.type==='snapshot')this.current.set(e.data as unknown as Job);else{this.events.update(v=>[...v,e]);if(e.type==='state')this.api.job(j.id).subscribe({next:x=>{this.current.set(x);this.loadDetails(j);if(['failed','cancelled'].includes(x.state))this.loadDiagnosis(j);}});if(e.type==='scene_progress')this.loadDetails(j);}});}
  loadDiagnosis(j:Job){this.api.diagnosis(j.id).subscribe({next:x=>{if(this.selected()?.id===j.id){this.diagnosis.set(x.diagnosis);this.recovery.set(x.recovery);}},error:()=>{if(this.selected()?.id===j.id){this.diagnosis.set(null);this.recovery.set(null);}}});}
  loadDetails(j:Job){this.api.details(j.channel,j.project).subscribe({next:d=>{if(this.selected()?.id===j.id)this.details.set(d);},error:()=>{if(this.selected()?.id===j.id)this.details.set(null);}});}
  prepare(j:Job,scene:number){this.busy.set(true);this.error.set('');this.api.prepareSceneRetry(j.id,scene).pipe(timeout(30000)).subscribe({next:()=>{this.busy.set(false);this.diagnosis.set(null);this.error.set('La escena está preparada. Pulsa Recuperar trabajo para continuar la producción.');},error:e=>{this.busy.set(false);this.error.set(typeof e.error?.detail==='string'?e.error.detail:'No se pudo preparar el reintento. Comprueba la conexión.');}});}
  startComfy(){this.comfyBusy.set(true);this.error.set('');this.api.startComfy().subscribe({next:r=>{this.comfyBusy.set(false);this.error.set(r.status==='available'?'ComfyUI ya responde. Revisa el proyecto antes de recuperarlo.':'Se solicitó iniciar Comfy Desktop. Espera a que cargue y comprueba su estado antes de recuperar el proyecto.');},error:e=>{this.comfyBusy.set(false);this.error.set(typeof e.error?.detail==='string'?e.error.detail:'No se pudo iniciar ComfyUI. Ábrelo manualmente.');}});}
  errorMessage(value:string|null|undefined){return value==='Production process failed; inspect local engine checkpoints'?'La producción no pudo completarse. Revisa el proyecto y sus escenas antes de reintentar.':value;}
  recover(j:Job){this.error.set('');this.api.submit(j.kind==='postproduction'?'postproduction':j.kind==='audio'?'audio':'recovery',{channel:j.channel,project:j.project,...(j.kind==='postproduction'?{source:j.source,use_channel_branding:!!j.branding}:{})}).subscribe({next:job=>{this.store.refreshJobs();this.select(job);},error:(e:any)=>this.error.set(typeof e.error?.detail==='string'?e.error.detail:'No se pudo solicitar la recuperación; revisa el estado del proyecto.')});}
  ngOnDestroy(){this.sub?.unsubscribe();}
  action(id:string,action:string){this.error.set('');this.api.action(id,action).subscribe({next:j=>{this.current.set(j);this.store.refreshJobs();},error:(e:any)=>this.error.set(typeof e.error?.detail==='string'?e.error.detail:'No se pudo completar la acción; el proceso podría seguir activo.')});}
  elapsed(j:Job){const start=Date.parse(j.created_at);const end=Date.parse(this.current()?.id===j.id?(this.current()?.updated_at||j.updated_at):j.updated_at);return Number.isFinite(start)&&Number.isFinite(end)?formatDuration(Math.max(0,(end-start)/1000)):'—';}
  sceneBar(s:Scene){return Math.max(4,Math.round(((s.generation_seconds||0)/this.maxGeneration())*100));}
  duration(value:number|null|undefined){return formatDuration(value);}
  label(s:string){return ({queued:'En cola',running:'En curso',cancellation_requested:'Cancelación solicitada',completed:'Completado',failed:'Fallido',cancelled:'Cancelado',interrupted:'Interrumpido'} as Record<string,string>)[s]||s;}
  sceneLabel(s:string|null|undefined){return ({completed:'Completado',generating:'Generando',pending:'Pendiente',technical_error:'Error técnico',rejected:'Rechazado',clips_completed:'Clips listos'} as Record<string,string>)[s||'']||s||'Sin estado';}
  kind(s:string){return ({new_video:'Nuevo video',video:'Video',audio:'Audio',postproduction:'Postproducción',recovery:'Recuperación'} as Record<string,string>)[s]||s;}
  eventLabel(s:string){return ({state:'Estado',stage:'Etapa',log:'Registro',scene_progress:'Escenas',artifact:'Archivo',error:'Error'} as Record<string,string>)[s]||s;}
  recoveryLabel(s:string|null|undefined){return ({timing_error:'La narración excede la duración disponible',missing_audio:'No se generó audio',integrity_error:'La entrega de audio no pasó la verificación',timing_mismatch:'La narración no coincide con el video'} as Record<string,string>)[s||'']||s||'Archivo de recuperación disponible';}
  seconds(value:number|null|undefined){return value==null||!Number.isFinite(value)?'—':`${value.toFixed(1)} s`;}
  eventText(e:JobEvent){const value=String(e.data['message']||e.data['state']||e.data['stage']||e.data['path']||(e.type==='scene_progress'?'Estado de escenas actualizado':''));return this.errorMessage(value)||'';}
}
