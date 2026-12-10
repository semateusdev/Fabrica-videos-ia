import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute,RouterLink } from '@angular/router';
import { forkJoin,Subscription } from 'rxjs';
import { Api } from '../core/api';
import { Artifact,Details,Job,Scene } from '../core/models';
import { formatDuration } from '../core/format';
import { FactoryStore } from '../core/store';
import { IconComponent } from '../shared/icon';
@Component({standalone:true,imports:[FormsModule,RouterLink,IconComponent],template:`
<div class="feature studio-page">
@if(!channel||!project){
  <div class="feature-header"><div><span class="eyebrow">TU ESPACIO DE CREACIÓN</span><h1>Estudio</h1><p>Selecciona un proyecto para comenzar.</p></div><a routerLink="/biblioteca" class="primary-button">Ir a la biblioteca <vf-icon name="arrow"/></a></div>
}@else if(loading()){
  <div class="empty">Cargando proyecto...</div>
}@else if(error()&&!details()){
  <div class="empty">{{error()}} <button class="text-link" (click)="load()">Reintentar</button></div>
}@else if(details();as d){
  <div class="feature-header studio-head">
    <div>
      <a routerLink="/biblioteca" class="back-link"><vf-icon name="back" [size]="16"/> Biblioteca</a>
      <span class="eyebrow">ESTUDIO DEL PROYECTO</span>
      <h1>{{d.name || d.project}}</h1>
      <div class="studio-meta">
        <span class="meta-chip"><vf-icon name="channels" [size]="14"/>{{channelName()}}</span>
        <span class="meta-chip"><vf-icon name="film" [size]="14"/>{{d.scenes.length}} escenas</span>
        <span class="meta-chip"><vf-icon name="clock" [size]="14"/>{{duration(totalGeneration())}}</span>
        <span class="meta-chip" [attr.data-state]="d.status">{{status(d.status)}}</span>
      </div>
    </div>
    <div class="actions"><a routerLink="/produccion" class="subtle-button"><vf-icon name="production"/> Ver producción</a></div>
  </div>

  <div class="studio-layout">
    <aside class="panel scene-panel">
      <div class="panel-title"><h2>Escenas</h2><span>{{d.scenes.length}}</span></div>
      @for(scene of d.scenes;track scene.id){
        <button class="scene-row" [class.active]="selectedScene()===scene.id" (click)="selectScene(scene.id)">
          <span class="scene-number">{{scene.id}}</span>
          <span class="scene-copy">
            <strong>Escena {{scene.id}}</strong>
            <small>{{scene.duration_seconds||'—'}} s · {{status(scene.status||'')}}</small>
            <span class="scene-time">{{duration(scene.generation_seconds)}}@if(scene.generation_time_estimated){ <em>estimado</em>}</span>
          </span>
          <vf-icon name="chevron" [size]="16"/>
        </button>
      }@empty{<p class="muted-note">Este proyecto aún no tiene escenas.</p>}
    </aside>

    <div class="studio-center">
      <section class="panel generation-strip">
        <div class="panel-title generation-head">
          <div><h2>Tiempos de generación</h2><p class="muted-note">Cuánto tardó cada video de escena.</p></div>
          <span class="generation-total">{{duration(totalGeneration())}}</span>
        </div>
        @if(timedScenes().length){
          <div class="generation-cards">
            @for(scene of timedScenes();track scene.id){
              <button class="generation-card" [class.active]="selectedScene()===scene.id" (click)="selectScene(scene.id)">
                <span class="generation-card-head"><strong>Escena {{scene.id}}</strong><small>{{duration(scene.generation_seconds)}}</small></span>
                <span class="generation-card-bar" aria-hidden="true"><i [style.width.%]="sceneBar(scene)"></i></span>
                <span class="generation-card-foot">{{scene.generation_time_estimated?'Estimado':'Medido'}} · {{status(scene.status||'')}}</span>
              </button>
            }
          </div>
        }@else{<p class="muted-note">Aún no hay tiempos registrados para este proyecto.</p>}
      </section>

      <section class="panel player-panel">
        <div class="panel-title">
          <div><h2>Vista previa</h2><p class="muted-note">{{selectedScene()?'Escena '+selectedScene():'Selecciona una escena o una versión'}}</p></div>
          <span>{{selectedVideo()?'Archivo existente':'Sin video seleccionado'}}</span>
        </div>
        @if(selectedVideo();as video){
          <video controls preload="metadata" [src]="api.media(channel,project,video)">Tu navegador no admite la reproducción de video.</video>
        }@else{
          <div class="player-empty"><vf-icon name="play" [size]="34"/><span>Selecciona un video disponible</span></div>
        }
        <div class="player-meta">
          <label class="video-select">Versión <select [ngModel]="selectedVideo()" (ngModelChange)="selectedVideo.set($event)"><option value="">Seleccionar video</option>@for(a of videos();track a.path){<option [value]="a.path">{{a.path}}</option>}</select></label>
          @if(scene();as s){<span class="meta-chip"><vf-icon name="clock" [size]="14"/>{{duration(s.generation_seconds)}}</span>}
        </div>
      </section>

      <section class="panel text-panel">
        <div class="panel-title"><h2>{{selectedScene()?'Escena '+selectedScene():'Historia y narración'}}</h2>@if(scene();as s){<span class="meta-chip">{{status(s.status||'')}}</span>}</div>
        @if(scene();as s){
          @if(s.narration_es){<h3>Narración</h3><p>{{s.narration_es}}</p>}
          <h3>Descripción cinematográfica</h3><p>{{s.t2v_prompt_en || s.prompt || 'No hay descripción disponible.'}}</p>
          @if(s.image_prompt){<h3>Descripción de imagen</h3><p>{{s.image_prompt}}</p>}
        }@else{
          <p>{{d.story || 'No hay historia disponible.'}}</p>
        }
      </section>
    </div>

    <aside class="studio-side">
      <section class="panel settings-panel project-summary">
        <h2><vf-icon name="clock"/> Resumen</h2>
        <div class="summary-grid">
          <div><span>Estado</span><strong>{{status(d.status)}}</strong></div>
          <div><span>Escenas</span><strong>{{d.scenes.length}}</strong></div>
          <div><span>Tiempo medido</span><strong>{{duration(totalGeneration())}}</strong></div>
          <div><span>Con tiempo</span><strong>{{timedScenes().length}} / {{d.scenes.length}}</strong></div>
        </div>
        @if(d.generation_time_estimated){<p class="muted-note">Incluye tiempos estimados a partir de las marcas disponibles.</p>}
      </section>

      <section class="panel settings-panel">
        <h2><vf-icon name="volume"/> Audio</h2>
        <p>Procesa el audio del proyecto sin regenerar video.</p>
        @if(channelConfig();as c){
          @if(channel==='timo'){<p class="muted-note">Ambiente: {{c.timo_ambience_enabled?'activado':'desactivado'}} · Efectos: {{c.timo_effects_enabled?'activados':'desactivados'}} · Sin voces ni música.</p>}
          @else{<p class="muted-note">Narración: {{c.narration_enabled?'activada':'desactivada'}} · Ambiente: {{ambience(c.ambience_category)}} · Efectos: {{c.sound_effects?'activados':'desactivados'}}</p>}
        }
        <button class="subtle-button wide" [disabled]="busy()||channelConfig()?.archived" (click)="submit('audio')">Producir audio</button>
        <p class="muted-note">Se usan los ajustes actuales del canal, guardados al enviar el trabajo.</p>
        <a routerLink="/canales" class="text-link">Configurar canal <vf-icon name="arrow" [size]="15"/></a>
      </section>

      <section class="panel settings-panel">
        <h2><vf-icon name="sparkles"/> Postproducción</h2>
        <p>Selecciona una entrega de audio existente.</p>
        <label>Video con audio<select [(ngModel)]="source"><option value="">Seleccionar entrega</option>@for(a of audioVideos();track a.path){<option [value]="a.path">{{a.path}}</option>}</select></label>
        @if(channel==='colombia_antano'){<label class="check-line"><input type="checkbox" [(ngModel)]="branding"> Usar marca del canal</label>}
        @if(channelConfig();as c){<p class="muted-note">Subtítulos: {{c.subtitles?'activados':'desactivados'}} · Marca de agua: {{c.watermark_enabled && (c.watermark || channel==='colombia_antano')?'activada':'sin imagen'}}</p>}
        <button class="primary-button wide" [disabled]="busy()||!source||channelConfig()?.archived" (click)="submit('postproduction')"><vf-icon name="play" [size]="16"/> Iniciar postproducción</button>
        <p class="muted-note">El motor verifica la entrega y conserva los originales.</p>
      </section>

      <section class="panel settings-panel version-panel">
        <h2><vf-icon name="plus"/> Nueva versión</h2>
        <p>Crea una versión nueva sin sobrescribir el video actual.</p>
        <div class="version-modes" role="radiogroup" aria-label="Alcance de la nueva versión">
          <label class="check-line"><input type="radio" name="version-mode" value="full" [checked]="versionMode==='full'" (change)="setVersionMode('full')"> Cambiar todo</label>
          <label class="check-line"><input type="radio" name="version-mode" value="scenes" [checked]="versionMode==='scenes'" [disabled]="!d.partial_version_available" (change)="setVersionMode('scenes')"> Solo algunas escenas</label>
        </div>
        @if(versionMode==='full'){
          <p class="muted-note">Se repetirá el flujo creativo completo y se generarán todas las escenas en un proyecto nuevo.</p>
        }@else if(d.partial_version_available){
          <div class="version-scenes">
            @for(s of d.scenes;track s.id){
              <label class="version-scene" [class.disabled]="s.status!=='completed'">
                <input type="checkbox" [checked]="versionSceneSelected(s.id)" [disabled]="s.status!=='completed'" (change)="toggleVersionScene(s.id,$any($event.target).checked)">
                <span>Escena {{s.id}}</span><small>{{status(s.status||'')}}</small>
              </label>
            }
          </div>
          <p class="muted-note">{{versionSceneCount()}} escenas seleccionadas. Las demás se reutilizan sin regenerar.</p>
        }@else{
          <p class="muted-note">La regeneración por escenas solo está disponible para proyectos de video T2V.</p>
        }
        <button class="primary-button wide" [disabled]="versionBusy()||channelConfig()?.archived||(versionMode==='scenes'&&!versionSceneCount())" (click)="createVersion()"><vf-icon name="plus" [size]="16"/> {{versionBusy()?'Creando versión…':'Crear nueva versión'}}</button>
        @if(versionMessage()){<p class="notice" role="status">{{versionMessage()}}</p>}
        @if(versionError()){<p class="form-error" role="alert">{{versionError()}}</p>}
      </section>

      <section class="panel settings-panel">
        <h2><vf-icon name="film"/> Archivos disponibles</h2>
        <p>{{artifacts().length}} archivos del proyecto</p>
        <a class="text-link" routerLink="/biblioteca">Abrir biblioteca <vf-icon name="arrow" [size]="15"/></a>
      </section>

      @if(channelConfig()?.archived){<p class="muted-note">Este canal está archivado; restáuralo para iniciar trabajos nuevos.</p>}
      @if(message()){<p class="notice" role="status">{{message()}}</p>}
      @if(error()){<p class="form-error" role="alert">{{error()}}</p>}
    </aside>
  </div>
}
</div>`,styles:[`
.version-modes{display:grid;gap:6px;margin:10px 0}
.version-modes .check-line{display:flex;align-items:center;gap:8px;margin:6px 0;color:var(--text-secondary)}
.version-scenes{display:grid;gap:5px;max-height:210px;overflow:auto;margin:10px 0;padding-right:4px}
.version-scene{display:grid!important;grid-template-columns:auto 1fr auto;align-items:center;gap:8px!important;margin:0!important;padding:7px 8px;border:1px solid var(--border);border-radius:8px;background:var(--input);cursor:pointer}
.version-scene.disabled{opacity:.55;cursor:not-allowed}
.version-scene input{accent-color:var(--primary);margin:0}
.version-scene small{color:var(--text-secondary);font-size:10px}
`]})
export class StudioComponent {
  private route=inject(ActivatedRoute);api=inject(Api);store=inject(FactoryStore);
  channel=this.route.snapshot.paramMap.get('channel')||'';project=this.route.snapshot.paramMap.get('project')||'';
  details=signal<Details|null>(null);artifacts=signal<Artifact[]>([]);loading=signal(false);busy=signal(false);error=signal('');message=signal('');
  selectedScene=signal<number|null>(null);selectedVideo=signal('');source='';branding=false;private subscription?:Subscription;
  versionMode:'full'|'scenes'='full';versionScenes=new Set<number>();versionBusy=signal(false);versionMessage=signal('');versionError=signal('');
  videos=computed(()=>this.artifacts().filter(a=>/\.(mp4|webm|mov)$/i.test(a.path)));
  audioVideos=computed(()=>this.videos().filter(a=>/final\/video_(narrado|sonido|sin_narracion)_/.test(a.path)));
  scene=computed(()=>this.details()?.scenes.find(s=>s.id===this.selectedScene()));
  channelConfig=computed(()=>this.store.channels().find(c=>c.id===this.channel));
  timedScenes=computed(()=>(this.details()?.scenes||[]).filter(s=>typeof s.generation_seconds==='number'&&(s.generation_seconds??0)>=0));
  totalGeneration=computed(()=>this.details()?.total_generation_seconds ?? (this.timedScenes().length?this.timedScenes().reduce((sum,s)=>sum+(s.generation_seconds||0),0):null));
  maxGeneration=computed(()=>Math.max(1,...this.timedScenes().map(s=>s.generation_seconds||0)));
  constructor(){if(this.channel&&this.project)this.load();}
  load(){this.loading.set(true);this.error.set('');forkJoin({details:this.api.details(this.channel,this.project),artifacts:this.api.artifacts(this.channel,this.project)}).subscribe({next:r=>{this.details.set(r.details);this.artifacts.set(r.artifacts);const v=this.videos().find(a=>a.path.startsWith('postproduction/')&&a.path.endsWith('.mp4'))||this.videos().find(a=>a.path.startsWith('final/'));if(!this.selectedVideo()&&v)this.selectedVideo.set(v.path);this.loading.set(false);},error:()=>{this.error.set('No se pudo cargar el proyecto.');this.loading.set(false);}});}
  selectScene(id:number){this.selectedScene.set(id);const path='videos/escena_'+String(id).padStart(3,'0')+'.mp4';if(this.videos().some(a=>a.path===path))this.selectedVideo.set(path);}
  submit(kind:'audio'|'postproduction'){this.busy.set(true);this.error.set('');this.message.set('');const body={channel:this.channel,project:this.project,...(kind==='postproduction'?{source:this.source,use_channel_branding:this.branding}:{})};this.api.submit(kind,body).subscribe({next:j=>{this.message.set('Trabajo enviado. Puedes seguir su progreso en Producción.');this.store.refreshJobs();this.subscription?.unsubscribe();this.subscription=this.api.events(j.id).subscribe(e=>{if(e.type==='state'&&['completed','failed','cancelled'].includes(String(e.data['state']))){this.busy.set(false);this.message.set(e.data['state']==='completed'?'Producción completada. Los archivos están disponibles.':'El trabajo terminó sin completarse.');this.load();this.store.refreshProjects();}if(e.type==='error'&&typeof e.data['message']==='string')this.error.set(e.data['message']);});},error:e=>{this.busy.set(false);this.error.set(e.status===409?'El canal está archivado o existe un trabajo activo o interrumpido para este proyecto.':'No se pudo iniciar el trabajo.');}});}
  setVersionMode(mode:'full'|'scenes'){if(mode==='scenes'&&!this.details()?.partial_version_available)return;this.versionMode=mode;this.versionError.set('');}
  versionSceneSelected(id:number){return this.versionScenes.has(id);}
  versionSceneCount(){return this.versionScenes.size;}
  toggleVersionScene(id:number,checked:boolean){const next=new Set(this.versionScenes);if(checked)next.add(id);else next.delete(id);this.versionScenes=next;this.versionError.set('');}
  createVersion(){
    if(this.versionBusy())return;
    if(this.versionMode==='scenes'&&!this.versionScenes.size){this.versionError.set('Selecciona al menos una escena para regenerar.');return;}
    this.versionBusy.set(true);this.versionMessage.set('');this.versionError.set('');
    const scenes=this.versionMode==='scenes'?Array.from(this.versionScenes).sort((a,b)=>a-b):[];
    this.api.createVersion(this.channel,this.project,this.versionMode,scenes).subscribe({
      next:j=>{this.versionBusy.set(false);this.versionMessage.set(`Nueva versión ${j.project} enviada a producción. El video actual se conserva.`);this.store.refreshProjects();this.store.refreshJobs();},
      error:e=>{this.versionBusy.set(false);const detail=typeof e.error?.detail==='string'?e.error.detail:'';this.versionError.set(detail||(e.status===409?'No se pudo crear la versión porque hay un trabajo activo o el canal está archivado.':e.status===422?'La selección de escenas no es válida para este proyecto.':'No se pudo crear la nueva versión.'));}
    });
  }
  ngOnDestroy(){this.subscription?.unsubscribe();}
  channelName(){return this.channelConfig()?.name||this.channel;}
  isLegacy(){return ['timo','colombia_antano'].includes(this.channel);}
  ambience(value:string|undefined){return ({auto:'automático según escena',none:'sin añadir',forest:'bosque',rain:'lluvia',river:'río',mountain_wind:'viento',custom:'audio propio'} as Record<string,string>)[value||'auto']||'automático según escena';}
  duration(value:number|null|undefined){return formatDuration(value);}
  sceneBar(s:Scene){return Math.max(4,Math.round(((s.generation_seconds||0)/this.maxGeneration())*100));}
  status(s:string){return ({completed:'Completado',clips_completed:'Clips listos',generating:'Generando',planned:'Planificado',created:'Creado',pending:'Pendiente',technical_error:'Error técnico',rejected:'Rechazado',failed:'Fallido'} as Record<string,string>)[s]||s;}
}
