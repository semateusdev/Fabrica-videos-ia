import {Component,inject,signal} from '@angular/core';
import {Api,TikTokStatus} from '../core/api';

@Component({selector:'vf-tiktok-integration',standalone:true,template:`
<details class="tiktok-setup"><summary>TikTok · conexión de cuenta</summary>
<p>Crea una aplicación con Login Kit y Content Posting API, y registra el Scope de subida. <a href="https://developers.tiktok.com/doc/login-kit-web/" target="_blank" rel="noopener noreferrer">Autorización oficial</a> · <a href="https://developers.tiktok.com/doc/content-posting-api-get-started/" target="_blank" rel="noopener noreferrer">Content Posting API</a></p>
<p class="muted-note">TikTok puede exigir revisión y aprobación. La aplicación solo envía un borrador a la bandeja del creador; tú completas la publicación en TikTok.</p>
<p>Estado: {{status()?.configured?'aplicación configurada':'falta configurar la aplicación'}}. Las credenciales se cifran para tu usuario de Windows.</p>
<label>Client key<input autocomplete="off" [value]="key" (input)="key=$any($event.target).value"></label>
<label>Client secret<input type="password" autocomplete="off" [value]="secret" (input)="secret=$any($event.target).value"></label>
<label>URL HTTPS de retorno registrada<input type="url" autocomplete="off" [value]="redirect" (input)="redirect=$any($event.target).value" placeholder="https://tu-dominio.example/tiktok/callback"></label>
<button class="subtle-button" [disabled]="busy() || !key || !secret || !redirect" (click)="configure()">Guardar aplicación</button>
@if(status()?.configured){<button class="subtle-button" [disabled]="busy()" (click)="authorize()">Autorizar cuenta de TikTok</button>}
@if(authUrl()){<p><a [href]="authUrl()" target="_blank" rel="noopener noreferrer">Abrir autorización de TikTok ↗</a></p><p>Tras autorizar, copia la dirección completa de retorno y pégala aquí antes de diez minutos. No compartas ni guardes esa dirección.</p><label>Dirección de retorno<input type="password" autocomplete="off" [value]="callback" (input)="callback=$any($event.target).value"></label><button class="subtle-button" [disabled]="busy() || !callback" (click)="complete()">Verificar cuenta</button>}
@for(account of status()?.accounts||[];track account.open_id){<div class="detail-line"><span>{{account.display_name}}<br>{{account.open_id}}<br>{{account.state==='connected'?(account.upload_ready?'Verificada para enviar borradores':'Conectada · permisos incompletos'):'Desconectada'}}</span><span class="actions"><button class="subtle-button" [disabled]="busy() || account.state!=='connected'" (click)="accountAction(account.open_id,'validate')">Verificar</button><button class="subtle-button" [disabled]="busy() || account.state!=='connected'" (click)="accountAction(account.open_id,'disconnect')">Desconectar</button></span></div>}
@if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
</details>`,styles:[`.tiktok-setup{border-top:1px solid #283735;padding:14px 0}.tiktok-setup summary{cursor:pointer;color:#baf2d5;font-weight:600}.tiktok-setup p{margin:12px 0}.tiktok-setup a{color:#a5f6d1;text-decoration:underline}.tiktok-setup label{display:grid;gap:8px;margin:14px 0;color:#bfd2c9}.tiktok-setup input{width:100%;padding:10px;background:#101a1b;color:#f2f7f5;border:1px solid #35534a;border-radius:9px}`]})
export class TikTokIntegrationComponent {
 private api=inject(Api);status=signal<TikTokStatus|null>(null);busy=signal(false);error=signal('');message=signal('');authUrl=signal('');key='';secret='';redirect='';callback='';
 constructor(){this.refresh();}
 refresh(){this.api.tiktokStatus().subscribe({next:s=>this.status.set(s),error:()=>this.error.set('No se pudo consultar TikTok.')});}
 configure(){this.busy.set(true);this.error.set('');this.api.tiktokCredentials(this.key,this.secret,this.redirect).subscribe({next:()=>{this.key='';this.secret='';this.redirect='';this.authUrl.set('');this.busy.set(false);this.message.set('Aplicación de TikTok guardada.');this.refresh();},error:()=>{this.secret='';this.busy.set(false);this.error.set('No se pudo guardar la aplicación o la URL de retorno.');}});}
 authorize(){this.busy.set(true);this.error.set('');this.api.tiktokAuthorize().subscribe({next:r=>{this.authUrl.set(r.authorization_url);this.busy.set(false);},error:()=>{this.busy.set(false);this.error.set('No se pudo iniciar la autorización.');}});}
 complete(){this.busy.set(true);this.error.set('');this.api.tiktokCallback(this.callback).subscribe({next:s=>{this.callback='';this.authUrl.set('');this.status.set(s);this.busy.set(false);this.message.set('Cuenta de TikTok verificada.');},error:()=>{this.callback='';this.authUrl.set('');this.busy.set(false);this.error.set('No se pudo verificar la autorización. Inicia el proceso de nuevo.');}});}
 accountAction(id:string,action:'validate'|'disconnect'){this.busy.set(true);this.error.set('');this.api.tiktokAccount(id,action).subscribe({next:()=>{this.busy.set(false);this.message.set(action==='validate'?'Cuenta verificada.':'Cuenta desconectada localmente.');this.refresh();},error:()=>{this.busy.set(false);this.error.set('No se pudo verificar o desconectar la cuenta.');}});}
}
