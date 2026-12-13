import { Component, EventEmitter, Input, OnChanges, Output, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api, FacebookAttempt, Publication } from '../core/api';

@Component({selector:'vf-facebook-action',standalone:true,imports:[FormsModule],template:`
<section class="facebook-action"><h3>Reel de Facebook</h3>
<p>Destino: <strong>{{pageName() || 'Página no verificada'}}</strong> · {{item.account_id || 'sin página asignada'}}</p>
<p class="muted-note">Video: {{item.project_id}} · SHA-256 {{item.artifact_hash}}</p>
@if(automaticActive()){<p class="notice">Publicación automática: {{automaticState()}}. El destino está autorizado para esta configuración.</p><button type="button" class="subtle-button" [disabled]="busy() || (attempt() !== null && attempt()?.state !== 'reserved')" (click)="cancelAutomatic()">Cancelar preparación automática</button>}
@if(!attempt() && !automaticActive()){
<p>Texto guardado: <strong>{{item.metadata?.title || 'Sin título'}}</strong></p><p>{{item.metadata?.description || 'Sin descripción'}}</p><p>{{item.metadata?.hashtags?.join(' ') || 'Sin hashtags'}}</p>
<p class="muted-note">Guarda los cambios antes de aprobar. Los Reels publicados en páginas son públicos; revisa el video, su texto y las opciones de uso de Facebook antes de continuar.</p>
<label>Destino del Reel<select [(ngModel)]="mode" (ngModelChange)="confirmed=false"><option value="PUBLISHED">Publicar en la página</option><option value="SCHEDULED">Programar en Facebook</option><option value="DRAFT">Guardar borrador en Facebook</option></select></label>
@if(mode==='SCHEDULED'){<label>Fecha y hora ({{scheduleTimezone()}})<input type="datetime-local" [(ngModel)]="scheduleTime" (ngModelChange)="confirmed=false"></label><p class="muted-note">Meta requiere una fecha entre 10 minutos y 29 días en el futuro; también se aplican las ventanas del canal.</p>}
<label>¿El Reel fue creado o editado con IA?<select [(ngModel)]="synthetic" (ngModelChange)="confirmed=false"><option value="">Selecciona</option><option value="yes">Sí</option><option value="no">No</option></select></label>
<label class="confirmation"><input type="checkbox" [(ngModel)]="confirmed"> Confirmo que revisé el video y la página; autorizo {{mode==='DRAFT'?'guardar este borrador':mode==='SCHEDULED'?'una publicación pública programada':'una publicación pública'}} en el destino indicado.</label>
<button type="button" class="subtle-button" [disabled]="busy() || !pageName() || !confirmed || !synthetic || !item.account_id || !item.metadata || (mode==='SCHEDULED' && !scheduleTime)" (click)="approve()">Aprobar este intento</button>
<p class="muted-note">La aprobación no inicia la carga. La publicación automática por canal todavía no está disponible.</p>
}@else if(attempt();as a){<p>Intento: <strong>{{label(a.state)}}</strong> · {{a.offset}} / {{a.total_bytes}} bytes</p>
@if(a.state==='reserved'){<button type="button" class="subtle-button" [disabled]="busy() || paused || automaticActive()" (click)="act('start')">Iniciar carga</button>}
@if(a.state==='session_ready'){<button type="button" class="subtle-button" [disabled]="busy() || paused" (click)="act('upload')">Enviar video</button>}
@if(a.state==='uploaded'){<button type="button" class="subtle-button" [disabled]="busy() || paused" (click)="act('finish')">Enviar solicitud aprobada a Facebook</button>}
@if(a.state==='outcome_unknown'){<p class="form-error">Resultado incierto. Consulta el estado antes de continuar. Si no hay identificador, revisa la página manualmente.</p>}
@if((a.state==='outcome_unknown' && a.video_id) || a.state==='processing' || a.state==='scheduled_remote'){<button type="button" class="subtle-button" [disabled]="busy()" (click)="act('reconcile')">Consultar estado en Facebook</button>}
@if(monitorNeedsReview() && ['outcome_unknown','processing','scheduled_remote'].includes(a.state)){<p class="form-error">La consulta automática se detuvo. Revisa la página y consulta el estado en Facebook.</p>}
@if(a.state==='manual_action_required'){<p class="form-error">La respuesta de Meta requiere revisión en la página.</p>}}
@if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
</section>`,styles:[`.facebook-action{margin-top:20px;padding-top:16px;border-top:1px solid #16434a}.facebook-action p{margin:9px 0;overflow-wrap:anywhere}.facebook-action .confirmation{display:flex;align-items:flex-start;gap:9px}.facebook-action .confirmation input{width:auto;flex:none;margin-top:4px}`]})
export class FacebookActionComponent implements OnChanges {
 @Input({required:true}) item!:Publication;@Input() paused=true;@Output() changed=new EventEmitter<void>();
 private api=inject(Api);attempt=signal<FacebookAttempt|null>(null);monitorNeedsReview=signal(false);automaticState=signal('');pageName=signal('');busy=signal(false);error=signal('');message=signal('');
 mode:'PUBLISHED'|'SCHEDULED'|'DRAFT'='PUBLISHED';synthetic='';confirmed=false;scheduleTime='';
 ngOnChanges(){const id=this.item?.id;if(!id)return;this.attempt.set(null);this.automaticState.set('');this.monitorNeedsReview.set(false);this.pageName.set('');this.confirmed=false;this.error.set('');
  this.api.facebookAttempt(id).subscribe({next:r=>{if(this.item.id===id){this.attempt.set(r.attempt);this.automaticState.set(r.automatic?.state || '');this.monitorNeedsReview.set(r.monitor?.state==='manual_action_required');}},error:()=>this.error.set('No se pudo consultar el intento.')});
  this.api.facebookStatus().subscribe({next:s=>{if(this.item.id===id)this.pageName.set(s.pages.find(p=>p.page_id===this.item.account_id && p.state==='connected')?.page_name||'');},error:()=>this.error.set('No se pudo consultar la página.')});}
 automaticActive(){return ['pending','working','waiting','ready'].includes(this.automaticState());}
 cancelAutomatic(){this.busy.set(true);this.api.cancelFacebookAutomatic(this.item.id).subscribe({next:()=>{this.automaticState.set('cancelled');this.busy.set(false);this.message.set('Preparación automática cancelada.');this.changed.emit();},error:()=>{this.busy.set(false);this.error.set('No se puede cancelar: la operación ya comenzó.');}});}
 approve(){if(!this.item.account_id || !this.confirmed || !this.synthetic || !this.pageName())return;let scheduled_publish_time:string|null=null;
  if(this.mode==='SCHEDULED'){const date=this.zonedToUtc(this.scheduleTime,this.scheduleTimezone());if(!this.scheduleTime || !date || Number.isNaN(date.getTime())){this.error.set('Fecha no válida.');return;}scheduled_publish_time=date.toISOString();}
  this.busy.set(true);this.error.set('');this.api.approveFacebook(this.item.id,{account_id:this.item.account_id,artifact_hash:this.item.artifact_hash,metadata_revision:this.item.metadata_revision,configuration_revision:this.item.configuration_revision,is_ai_generated:this.synthetic==='yes',video_state:this.mode,scheduled_publish_time,confirmed:true}).subscribe({next:a=>{this.attempt.set(a);this.busy.set(false);this.message.set('Intento aprobado; la carga aún no ha comenzado.');},error:e=>{this.busy.set(false);this.error.set(e&&e.status===409?(e.error&&e.error.detail)||'No se pudo aprobar. Revisa página, permisos, fecha y verificación del video.':'No se pudo aprobar. Revisa página, permisos, fecha y verificación del video.');}});}
 act(action:'start'|'upload'|'finish'|'reconcile'){const a=this.attempt();if(!a)return;this.busy.set(true);this.error.set('');this.api.facebookAttemptAction(a.id,action).subscribe({next:r=>{this.attempt.set(r);this.busy.set(false);this.message.set('Estado actualizado.');this.changed.emit();},error:()=>{this.busy.set(false);this.error.set('No se pudo completar la operación. Revisa si el resultado es incierto antes de continuar.');this.changed.emit();}});}
scheduleTimezone(){return this.item?.recommendation_timezone||'America/Bogota';}
 zoneOffset(date:Date,zone:string){const parts:Record<string,string>={};for(const part of new Intl.DateTimeFormat('en-US',{timeZone:zone,hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'}).formatToParts(date)){if(part.type!=='literal')parts[part.type]=part.value;}const asUTC=Date.UTC(+parts['year'],+parts['month']-1,+parts['day'],+parts['hour']%24,+parts['minute'],+parts['second']);return asUTC-date.getTime();}
 zonedToUtc(value:string,zone:string){const match=/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value);if(!match)return null;const wall=Date.UTC(+match[1],+match[2]-1,+match[3],+match[4],+match[5]);let guess=wall;for(let i=0;i<2;i++)guess=wall-this.zoneOffset(new Date(guess),zone);return new Date(guess);}
  label(value:string){return ({reserved:'Aprobado',starting:'Iniciando',session_ready:'Listo para enviar',uploading:'Enviando',uploaded:'Video enviado',finishing:'Enviando solicitud',processing:'Procesando',scheduled_remote:'Programado en Facebook',published:'Publicado',draft:'Borrador',failed:'Fallido',outcome_unknown:'Resultado incierto',manual_action_required:'Requiere revisión'} as Record<string,string>)[value]||value;}
}
