import {Component,EventEmitter,Input,OnChanges,Output,inject,signal} from '@angular/core';
import {Api,Publication,TikTokAttempt} from '../core/api';

@Component({selector:'vf-tiktok-action',standalone:true,template:`
<section class="tiktok-official"><h3>Envío oficial a la bandeja de TikTok</h3>
<p class="muted-note">Este flujo envía un borrador mediante la Content Posting API. No publica automáticamente: cuando TikTok lo recibe, debes completar título, controles, divulgaciones y publicación dentro de TikTok.</p>
@if(!item.account_id){<p>Selecciona primero una cuenta de TikTok autorizada en <strong>Canales → Publicación</strong>.</p>}
@if(item.account_id && !attempt()){<label class="consent"><input type="checkbox" [checked]="approved" (change)="approved=$any($event.target).checked"> Autorizo enviar el archivo verificado de este intento a la bandeja privada de {{item.account_id}}.</label><button type="button" class="subtle-button" [disabled]="busy() || !approved" (click)="approve()">Reservar y aprobar borrador</button>}
@if(attempt();as a){<div class="detail-line"><span>Intento {{a.id}}<br>{{state(a.state)}} · {{progress(a)}}</span><span>{{a.publish_id || 'Sin identificador remoto'}}</span></div><p class="muted-note">Inicio remoto y cada bloque son acciones explícitas. Un resultado incierto no se repite.</p>
@if(a.state==='reserved'){<button type="button" class="subtle-button" [disabled]="busy() || paused" (click)="act('start')">{{paused?'Publicación en pausa':'Iniciar carga remota'}}</button><button type="button" class="subtle-button" [disabled]="busy()" (click)="act('cancel')">Cancelar antes de enviar</button>}
@if(a.state==='session_ready' || a.state==='transferring'){<button type="button" class="subtle-button" [disabled]="busy() || paused" (click)="act('send-next')">Enviar siguiente bloque</button>}
@if(a.state==='awaiting_status' || a.state==='processing' || a.state==='awaiting_user'){<button type="button" class="subtle-button" [disabled]="busy()" (click)="act('check-status')">Consultar estado en TikTok</button>}
@if(a.state==='awaiting_user'){<p class="notice">El video ya está en la bandeja de TikTok. La publicación no está confirmada; termínala en TikTok y después consulta el estado.</p>}
@if(a.state==='outcome_unknown'){<p class="form-error">El resultado es incierto. No se reintentará automáticamente. Revisa la bandeja y la conexión antes de crear otro intento.</p>}
@if(a.state==='failed'){<p class="form-error">TikTok rechazó la carga: {{a.fail_reason || 'revisa el archivo y los permisos'}}.</p>}
@if(a.state==='published'){<p class="notice">TikTok confirmó la publicación completa. No se proporcionó una URL pública verificable.</p>}}
@if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
</section>`,styles:[`.tiktok-official{margin-top:18px;padding-top:16px;border-top:1px solid #16434a}.tiktok-official p{margin:9px 0}.tiktok-official .consent{display:flex;gap:10px;align-items:flex-start;margin:12px 0}.tiktok-official .consent input{margin-top:3px}`]})
export class TikTokActionComponent implements OnChanges {
 @Input({required:true}) item!:Publication;@Input() paused=true;@Output() changed=new EventEmitter<void>();
 api=inject(Api);attempt=signal<TikTokAttempt|null>(null);busy=signal(false);error=signal('');message=signal('');approved=false;
 ngOnChanges(){this.approved=false;this.load();}
 load(){this.error.set('');this.message.set('');this.api.tiktokAttempt(this.item.id).subscribe({next:r=>this.attempt.set(r.attempt),error:()=>this.error.set('No se pudo consultar el intento de TikTok.')});}
 approve(){if(!this.item.account_id)return;this.start();this.api.approveTikTok(this.item.id,{account_id:this.item.account_id,artifact_hash:this.item.artifact_hash,metadata_revision:this.item.metadata_revision,configuration_revision:this.item.configuration_revision,confirmed:true}).subscribe({next:a=>{this.attempt.set(a);this.approved=false;this.busy.set(false);this.message.set('Borrador aprobado. Aún no se envió ningún bloque.');this.changed.emit();},error:(e:any)=>{this.busy.set(false);this.error.set(e?.error?.detail||'Falta verificar el video o la cuenta. Ejecuta la inspección y revisa los permisos.');}});}
 act(action:'start'|'send-next'|'check-status'|'cancel'){this.start();this.api.tiktokAttemptAction(this.attempt()!.id,action).subscribe({next:a=>{this.attempt.set(a);this.busy.set(false);this.message.set(action==='check-status'?'Estado consultado en TikTok.':action==='cancel'?'Intento cancelado antes de enviar.':'Acción confirmada por TikTok.');this.changed.emit();},error:(e:any)=>{this.busy.set(false);this.error.set(e?.error?.detail||'La acción requiere revisión. Consulta el estado antes de intentarlo otra vez.');this.load();}});}
 start(){this.busy.set(true);this.error.set('');this.message.set('');}
 progress(a:TikTokAttempt){return `${a.offset} / ${a.total_bytes} bytes · ${a.total_chunks} bloque(s)`;}
 state(value:string){return ({reserved:'Aprobado, sin enviar',starting:'Iniciando',session_ready:'Sesión lista',sending_chunk:'Enviando bloque',transferring:'Enviando',awaiting_status:'Todos los bloques enviados',processing:'TikTok procesando',awaiting_user:'Borrador en bandeja TikTok',published:'Publicación confirmada por TikTok',failed:'Fallido',outcome_unknown:'Resultado incierto',cancelled:'Cancelado'} as Record<string,string>)[value]||value;}
}
