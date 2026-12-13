import { Component,EventEmitter,Input,OnChanges,Output,inject,signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Observable } from 'rxjs';
import { Api,MediaReport,Publication } from '../core/api';

@Component({selector:'vf-tiktok-manual',standalone:true,imports:[FormsModule],template:`
<section class="tiktok-manual"><h3>Preparación para TikTok</h3>
<p>Este video requiere publicación manual. La aplicación no lo ha subido ni publicado en TikTok.</p>
@if(mediaState()){<p>Inspección automática: {{mediaLabel()}}. La aceptación final corresponde a TikTok.</p>}
@if(derivativeState()==='ready'){<p><a [href]="api.publicationDerivative(item.id)">Descargar copia técnica verificada ↓</a></p><p class="muted-note">Copia adaptada del original; revisa imagen, audio, marca de agua y declaraciones antes de publicarla manualmente.</p>}
@if(derivativeReport();as report){<p class="muted-note">Copia: {{report.observed.width}} × {{report.observed.height}} · {{report.observed.frame_rate}} fps · {{report.observed.video_codec}} / {{report.observed.audio_codec}}. TikTok no ha confirmado la copia.</p>}
@if(derivativeState()==='failed'){<p class="form-error">La copia técnica requiere revisión. El video original sigue disponible.</p>}
<p class="muted-note">Revisa el video, su marca de agua, la audiencia, los controles de interacción y las declaraciones de contenido sintético o comercial en TikTok. La compatibilidad y elegibilidad dependen de la plataforma.</p>
<p><a [href]="api.publicationDownload(item.id)">Descargar video con integridad verificada ↓</a> · <a href="https://developers.tiktok.com/docs/en/content-sharing-guidelines" target="_blank" rel="noopener noreferrer">Requisitos de TikTok ↗</a></p>
<button type="button" class="subtle-button" [disabled]="!item.metadata" (click)="copy()">Copiar texto guardado y hashtags</button><button type="button" class="subtle-button" [disabled]="telegramBusy()" (click)="sendTelegram('video')">Enviar video por Telegram</button><button type="button" class="subtle-button" [disabled]="telegramBusy() || !item.metadata" (click)="sendTelegram('text')">Enviar texto y hashtags por Telegram</button>
@if(item.manual_reminder_at){<p>Recordatorio manual: <strong>{{display(item.manual_reminder_at)}}</strong> · {{item.recommendation_timezone || 'America/Bogota'}}</p>
<button type="button" class="subtle-button" [disabled]="busy()" (click)="cancel()">Cancelar recordatorio</button>}
<details><summary>{{item.manual_reminder_at?'Cambiar recordatorio':'Crear recordatorio'}}</summary>
<p class="muted-note">Introduce la fecha en UTC. El aviso no publica el video; el servicio debe estar activo para entregarlo.</p>
<label>Fecha y hora UTC<input type="datetime-local" [(ngModel)]="dueTime"></label>
@if(dueTime){<p>Hora en {{item.recommendation_timezone || 'America/Bogota'}}: {{preview()}}</p>}
<button type="button" class="subtle-button" [disabled]="busy() || !dueTime" (click)="schedule()">Guardar recordatorio</button></details>
@if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
</section>`,styles:[`.tiktok-manual{margin-top:20px;padding-top:16px;border-top:1px solid #16434a}.tiktok-manual p{margin:9px 0}.tiktok-manual a{color:#00f5e5;text-decoration:underline}.tiktok-manual details{margin-top:14px}.tiktok-manual summary{cursor:pointer;color:#00f5e5}`]})
export class TikTokManualComponent implements OnChanges {
 @Input({required:true}) item!:Publication;@Output() changed=new EventEmitter<void>();
 api=inject(Api);busy=signal(false);telegramBusy=signal(false);message=signal('');error=signal('');mediaState=signal('');derivativeState=signal('');derivativeReport=signal<MediaReport|null>(null);dueTime='';
 ngOnChanges(){this.dueTime='';this.error.set('');this.message.set('');this.mediaState.set('');this.derivativeState.set('');this.derivativeReport.set(null);const id=this.item?.id;if(id)this.api.manualMediaStatus(id).subscribe({next:r=>{if(this.item.id===id){this.mediaState.set(r.inspection?.state || '');this.derivativeState.set(r.inspection?.derivative?.state || '');this.derivativeReport.set(r.inspection?.derivative?.report || null);}},error:()=>{if(this.item.id===id)this.mediaState.set('unavailable');}});}
 mediaLabel(){return ({pending:'pendiente',working:'en curso',done:'completada; consulta el informe del archivo',failed:'requiere revisión',cancelled:'cancelada',unavailable:'estado no disponible'} as Record<string,string>)[this.mediaState()] || 'estado no disponible';}
 display(value:string){try{return new Intl.DateTimeFormat('es-CO',{dateStyle:'medium',timeStyle:'short',timeZone:this.item.recommendation_timezone||'America/Bogota'}).format(new Date(value));}catch{return 'Fecha no disponible';}}
 preview(){const value=new Date(this.dueTime+'Z');return Number.isNaN(value.getTime())?'Fecha no válida':this.display(value.toISOString());}
 async sendTelegram(kind:'video'|'text'){if(this.telegramBusy())return;this.telegramBusy.set(true);this.error.set('');this.message.set('');const request:Observable<unknown>=kind==='video'?this.api.sendTelegramVideo(this.item.id):this.api.sendTelegramText(this.item.id);request.subscribe({next:()=>{this.telegramBusy.set(false);this.message.set(kind==='video'?'Video enviado a Telegram.':'Texto y hashtags enviados en un mensaje independiente.');},error:(e:any)=>{this.telegramBusy.set(false);this.error.set(e.status===409?(e.error?.detail||'Telegram no est\u00e1 habilitado.'):'No se pudo enviar por Telegram.');}});}
 async copy(){const m=this.item.metadata;if(!m)return;try{await navigator.clipboard.writeText([m.title,m.description,m.hashtags.join(' ')].filter(Boolean).join('\n\n'));this.message.set('Texto guardado copiado.');this.error.set('');}catch{this.error.set('No se pudo copiar. Puedes seleccionar el texto guardado.');}}
 schedule(){if(!this.dueTime)return;const due=new Date(this.dueTime+'Z');if(Number.isNaN(due.getTime())){this.error.set('Fecha no válida.');return;}this.busy.set(true);this.error.set('');this.api.setManualReminder(this.item.id,due.toISOString()).subscribe({next:()=>{this.busy.set(false);this.changed.emit();},error:()=>{this.busy.set(false);this.error.set('No se pudo guardar. Revisa la ventana y la configuración del canal.');}});}
 cancel(){this.busy.set(true);this.error.set('');this.api.cancelManualReminder(this.item.id).subscribe({next:()=>{this.busy.set(false);this.changed.emit();},error:()=>{this.busy.set(false);this.error.set('No se pudo cancelar el recordatorio.');}});}
}
