import { Component, inject, signal } from '@angular/core';
import { Api, TelegramStatus } from '../core/api';
import { YouTubeIntegrationComponent } from './youtube-integration';
import { FacebookIntegrationComponent } from './facebook-integration';
import { TikTokIntegrationComponent } from './tiktok-integration';

@Component({selector:'vf-integrations', standalone:true, imports:[YouTubeIntegrationComponent,FacebookIntegrationComponent,TikTokIntegrationComponent], template:`
<section class="panel info-panel integration-panel">
  <span class="eyebrow">CONEXIONES SEGURAS</span><h2>Integraciones</h2>
  <p>Configura un bot para comprobar el envío a un destinatario autorizado.</p>
  <p class="muted-note">Los avisos de cola, inicio, escenas, audio, montaje, publicación y errores se guardan en la aplicación. Telegram es opcional.</p>
  <div class="detail-line"><span>Telegram</span><strong>{{status()?.configured ? (status()?.recipient_verified ? 'Destinatario confirmado' : 'Bot verificado · falta destinatario') : 'Sin configurar'}}</strong></div>
  @if(status()?.configured){<p class="muted-note">Bot: {{status()?.bot_name}} · &#64;{{status()?.username}} @if(status()?.recipient_verified){<br>Destinatario: {{status()?.recipient_name}}}</p>}
  <details><summary>1. Configurar o reemplazar el bot</summary>
    <p>Crea un bot con <a href="https://t.me/BotFather" target="_blank" rel="noopener noreferrer">BotFather</a> y copia su token. <a href="https://core.telegram.org/bots/features#botfather" target="_blank" rel="noopener noreferrer">Guía oficial</a></p>
    <label class="integration-field">Token del bot<input type="password" autocomplete="off" [value]="token" (input)="token=$any($event.target).value" placeholder="Token de BotFather"></label>
    <button class="subtle-button" [disabled]="busy() || !token" (click)="configure()">Verificar y guardar</button>
    <p class="muted-note">El token se protege para tu usuario de Windows. Al reemplazarlo debes confirmar el destinatario de nuevo.</p>
  </details>
  @if(status()?.configured){<details><summary>2. Vincular destinatario</summary>
    <p>Inicia una vinculación y abre el bot con el enlace. Telegram enviará el código temporal al pulsar «Iniciar».</p>
    <button class="subtle-button" [disabled]="busy()" (click)="begin()">Crear código temporal</button>
    @if(pairing();as p){<p class="muted-note">También puedes enviar este mensaje al bot: <strong>/start {{p.code}}</strong>. Caduca en 10 minutos.</p><p><a [href]="'https://t.me/'+p.username+'?start='+p.code" target="_blank" rel="noopener noreferrer">Abrir bot en Telegram ↗</a></p><button class="subtle-button" [disabled]="busy()" (click)="discover()">Buscar mi chat</button>}
    @if(candidate();as c){<p>Chat encontrado: <strong>{{c.name}}</strong> · {{c.id}}</p><button class="primary-button" [disabled]="busy()" (click)="confirm(c.id)">Confirmar este destinatario</button>}
    <p class="muted-note">El chat debe ser privado y enviar el código. Para usar un ID manual, comprueba que coincida con el mostrado antes de confirmar.</p>
  </details>
  <div class="actions integration-actions"><button class="subtle-button" [disabled]="busy()" (click)="action('test-connection')">Comprobar bot</button><button class="subtle-button" [disabled]="busy() || !status()?.recipient_verified" (click)="action('test-message')">Enviar prueba</button><button class="subtle-button" [disabled]="busy()" (click)="action('disconnect')">Desconectar</button></div>
  <label class="integration-field"><span><input type="checkbox" [checked]="telegramEnabled()" [disabled]="busy() || !status()?.recipient_verified" (change)="setNotifications($any($event.target).checked)"> Enviar nuevos avisos a Telegram</span></label><p class="muted-note">Si cambias el bot o destinatario, debes activar esta opción de nuevo.</p>}
  <details (toggle)="loadHistory()"><summary>Historial de avisos</summary>@if(history().length){@for(item of history();track item.id){<div class="detail-line"><span class="history-message">{{item.message}}<br>{{item.created_at}}</span><strong>{{deliveryLabel(item.telegram_state)}}</strong></div>}}@else{<p class="muted-note">No hay avisos registrados.</p>}</details>
  @if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
  <vf-youtube-integration/><vf-facebook-integration/><vf-tiktok-integration/>
</section>`,styles:[`.integration-panel{margin-top:18px}.integration-panel details{border-top:1px solid #102e34;padding:14px 0}.integration-panel summary{cursor:pointer;color:#00f5e5;font-weight:600}.integration-panel details p{margin:12px 0}.integration-panel a{color:#00f5e5;text-decoration:underline}.history-message{white-space:pre-line}.integration-field{display:grid;gap:8px;margin:14px 0;color:#94adb3}.integration-field input[type=password]{width:100%;padding:10px;background:#081b20;color:#f0f7f8;border:1px solid #16434a;border-radius:9px}.integration-actions{margin:16px 0}`]})
export class IntegrationsComponent {
  private api=inject(Api); status=signal<TelegramStatus|null>(null); pairing=signal<{code:string;expires_at:string;username:string}|null>(null); candidate=signal<{id:string;name:string}|null>(null); busy=signal(false); error=signal(''); message=signal(''); telegramEnabled=signal(false); history=signal<{id:string;message:string;created_at:string;telegram_state:string|null}[]>([]); token='';
  constructor(){this.load();}
  load(){this.api.telegramStatus().subscribe({next:s=>{this.status.set(s);if(s.configured)this.loadPreferences();},error:()=>this.error.set('No se pudo consultar Telegram.')});}
  loadPreferences(){this.api.notificationPreferences().subscribe({next:p=>this.telegramEnabled.set(p.telegram_enabled),error:()=>this.error.set('No se pudieron consultar las preferencias de avisos.')});}
  loadHistory(){this.api.notifications().subscribe({next:h=>this.history.set(h),error:()=>this.error.set('No se pudo consultar el historial de avisos.')});}
  deliveryLabel(state:string|null){return ({queued:'Pendiente',sending:'Enviando',sent:'Enviado',outcome_unknown:'Resultado incierto',cancelled:'Cancelado'} as Record<string,string>)[state||'']||'Solo aplicación';}
  setNotifications(enabled:boolean){this.start();this.api.setNotificationPreferences(enabled).subscribe({next:p=>{this.telegramEnabled.set(p.telegram_enabled);this.busy.set(false);},error:()=>{this.loadPreferences();this.fail();}});}
  private start(){this.busy.set(true);this.error.set('');this.message.set('');}
  private fail(){this.busy.set(false);this.error.set('No se pudo completar la operación. Comprueba el bot, la conexión y la vinculación.');}
  configure(){this.start();this.api.telegramCredential(this.token).subscribe({next:s=>{this.token='';this.status.set(s);this.telegramEnabled.set(false);this.pairing.set(null);this.candidate.set(null);this.busy.set(false);this.message.set('Bot verificado y guardado.');},error:()=>{this.token='';this.fail();}});}
  begin(){this.start();this.api.telegramPairing().subscribe({next:p=>{this.pairing.set(p);this.candidate.set(null);this.busy.set(false);},error:()=>this.fail()});}
  discover(){this.start();this.api.telegramDiscover().subscribe({next:r=>{this.candidate.set(r.candidate);this.busy.set(false);if(!r.candidate)this.error.set(r.ambiguous?'Más de un chat usó el código. Crea uno nuevo.':'Aún no se encontró el código. Envíalo al bot y vuelve a buscar.');},error:()=>this.fail()});}
  confirm(id:string){this.start();this.api.telegramConfirm(id).subscribe({next:s=>{this.status.set(s);this.telegramEnabled.set(false);this.pairing.set(null);this.candidate.set(null);this.busy.set(false);this.message.set('Destinatario confirmado.');},error:()=>this.fail()});}
  action(action:'test-connection'|'test-message'|'disconnect'){this.start();this.api.telegramAction(action).subscribe({next:()=>{this.busy.set(false);if(action==='disconnect'){this.pairing.set(null);this.candidate.set(null);this.load();}this.message.set(action==='test-message'?'Mensaje de prueba enviado.':action==='test-connection'?'Identidad del bot verificada.':'Bot desconectado.');},error:()=>this.fail()});}
}
