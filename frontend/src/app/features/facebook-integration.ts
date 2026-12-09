import { Component, inject, signal } from '@angular/core';
import { Api, FacebookStatus } from '../core/api';

@Component({selector:'vf-facebook-integration',standalone:true,template:`
<details class="facebook-setup"><summary>Facebook · conexión de páginas</summary>
<p>Crea una aplicación de Meta con Facebook Login y autoriza <strong>pages_show_list</strong>, <strong>pages_read_engagement</strong> y <strong>pages_manage_posts</strong>. Se necesita una página con la tarea de crear contenido. <a href="https://developers.facebook.com/docs/facebook-login/guides/advanced/manual-flow/" target="_blank" rel="noopener noreferrer">Guía oficial ↗</a></p>
<p class="muted-note">Debes disponer de una URL HTTPS propia de retorno y registrarla exactamente en Meta. La aplicación local no se expone a internet ni crea esa infraestructura. Según el tipo de aplicación, Meta puede exigir revisión y permisos avanzados.</p>
<p>Estado: {{status()?.configured?'aplicación configurada':'falta configurar la aplicación'}}. Cada Reel requiere aprobación explícita.</p>
<label>ID de aplicación<input autocomplete="off" [value]="appId" (input)="appId=$any($event.target).value"></label>
<label>Secreto de aplicación<input type="password" autocomplete="off" [value]="secret" (input)="secret=$any($event.target).value"></label>
<label>URL HTTPS de retorno registrada<input type="url" autocomplete="off" [value]="redirect" (input)="redirect=$any($event.target).value" placeholder="https://tu-dominio.example/retorno"></label>
<button class="subtle-button" [disabled]="busy() || !appId || !secret || !redirect" (click)="configure()">Guardar aplicación</button>
<p class="muted-note">Las credenciales se protegen para tu usuario de Windows. Reemplazar la aplicación desconecta las páginas anteriores.</p>
@if(status()?.configured){<p>Retorno registrado: {{status()?.redirect_uri}}</p><button class="subtle-button" [disabled]="busy()" (click)="authorize()">Autorizar páginas</button>}
@if(authUrl()){<p><a [href]="authUrl()" target="_blank" rel="noopener noreferrer">Abrir autorización de Meta ↗</a></p><p>Tras autorizar, copia la dirección completa de retorno desde el navegador y pégala aquí antes de diez minutos. Usa únicamente tu propio destino HTTPS.</p>
<label>Dirección de retorno<input type="password" autocomplete="off" [value]="callback" (input)="callback=$any($event.target).value"></label><button class="subtle-button" [disabled]="busy() || !callback" (click)="complete()">Verificar páginas</button>}
@for(page of status()?.pages||[];track page.page_id){<div class="detail-line"><span>{{page.page_name}} · {{page.page_id}}<br>{{page.state==='connected'?'Verificada para crear contenido':page.state==='limited'?'Permisos o tareas insuficientes':'Desconectada'}}<br>Permisos: {{page.scopes.join(', ')}}</span><span class="actions"><button class="subtle-button" [disabled]="busy() || page.state==='disconnected'" (click)="pageAction(page.page_id,'validate')">Verificar</button><button class="subtle-button" [disabled]="busy() || page.state==='disconnected'" (click)="pageAction(page.page_id,'disconnect')">Desconectar</button></span></div>}
@if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
</details>`,styles:[`.facebook-setup{border-top:1px solid #283735;padding:14px 0}.facebook-setup summary{cursor:pointer;color:#baf2d5;font-weight:600}.facebook-setup p{margin:12px 0}.facebook-setup a{color:#a5f6d1;text-decoration:underline}.facebook-setup label{display:grid;gap:8px;margin:14px 0;color:#bfd2c9}.facebook-setup input{width:100%;padding:10px;background:#101a1b;color:#f2f7f5;border:1px solid #35534a;border-radius:9px}`]})
export class FacebookIntegrationComponent {
 private api=inject(Api);status=signal<FacebookStatus|null>(null);busy=signal(false);error=signal('');message=signal('');authUrl=signal('');appId='';secret='';redirect='';callback='';
 constructor(){this.refresh();}
 refresh(){this.api.facebookStatus().subscribe({next:s=>this.status.set(s),error:()=>this.error.set('No se pudo consultar Facebook.')});}
 configure(){this.busy.set(true);this.error.set('');this.api.facebookCredentials(this.appId,this.secret,this.redirect).subscribe({next:()=>{this.appId='';this.secret='';this.redirect='';this.authUrl.set('');this.busy.set(false);this.message.set('Aplicación guardada.');this.refresh();},error:()=>{this.secret='';this.busy.set(false);this.error.set('No se pudo guardar la aplicación o la URL de retorno.');}});}
 authorize(){this.busy.set(true);this.error.set('');this.api.facebookAuthorize().subscribe({next:r=>{this.authUrl.set(r.authorization_url);this.busy.set(false);},error:()=>{this.busy.set(false);this.error.set('No se pudo iniciar la autorización.');}});}
 complete(){this.busy.set(true);this.error.set('');this.api.facebookCallback(this.callback).subscribe({next:s=>{this.callback='';this.authUrl.set('');this.status.set(s);this.busy.set(false);this.message.set('Páginas consultadas en Meta.');},error:()=>{this.callback='';this.authUrl.set('');this.busy.set(false);this.error.set('No se pudo verificar la autorización. Inicia el proceso de nuevo.');}});}
 pageAction(id:string,action:'validate'|'disconnect'){this.busy.set(true);this.api.facebookPage(id,action).subscribe({next:()=>{this.busy.set(false);this.message.set(action==='validate'?'Página verificada.':'Página desconectada localmente.');this.refresh();},error:()=>{this.busy.set(false);this.error.set('No se pudo verificar o desconectar la página.');this.refresh();}});}
}
