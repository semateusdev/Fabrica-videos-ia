import { Component, inject, signal } from '@angular/core';
import { Api, FacebookPage, FacebookStatus } from '../core/api';

@Component({selector:'vf-facebook-integration',standalone:true,template:`
<details class="facebook-setup"><summary>Facebook · conexión de páginas</summary>
<p>Conecta una página sin alojamiento público. Para publicar Reels se requieren <strong>pages_show_list</strong>, <strong>pages_read_engagement</strong> y <strong>pages_manage_posts</strong>, además de la tarea de crear contenido en la página.</p>
<div class="method-switch" role="tablist" aria-label="Método de conexión de Facebook">
  <button type="button" [class.active]="method()==='page_token'" (click)="method.set('page_token')">Conectar mediante token de página</button>
  <button type="button" [class.active]="method()==='oauth'" (click)="method.set('oauth')">Conectar mediante OAuth</button>
</div>

@if(method()==='page_token'){
  <section class="setup-card">
    <h3>Token de acceso de página</h3>
    <p>Abre el <a href="https://developers.facebook.com/tools/explorer/" target="_blank" rel="noopener noreferrer">Graph API Explorer oficial</a>, selecciona tu aplicación, añade los permisos indicados, genera el token y elige la página correcta como identidad. Copia el <strong>Page Access Token</strong>, no un token de usuario.</p>
    <p class="muted-note">Este método no necesita URL de retorno ni expone el backend local. El token se cifra para tu usuario de Windows y nunca se muestra de nuevo. No lo compartas ni lo pegues en documentos.</p>
    @if(replacingPage()){<p class="notice">Pega el nuevo token para reemplazar la credencial de la página seleccionada. El token debe representar esa misma página.</p>}
    <label>Token de acceso de página<input type="password" autocomplete="new-password" spellcheck="false" [value]="token" (input)="token=$any($event.target).value"></label>
    <div class="credential-grid">
      <label>Meta App ID <span class="optional">(opcional si ya existe)</span><input autocomplete="off" [value]="connectionAppId" (input)="connectionAppId=$any($event.target).value" placeholder="ID de VideoFactory"></label>
      <label>Meta App Secret <span class="optional">(opcional si ya existe)</span><input type="password" autocomplete="new-password" [value]="connectionSecret" (input)="connectionSecret=$any($event.target).value" placeholder="Secreto de la aplicación"></label>
    </div>
    <p class="muted-note">Si dejas ambas credenciales de aplicación vacías, se reutilizarán las ya guardadas. Meta debe informar que el token es de tipo <strong>PAGE</strong>, pertenece a la misma aplicación y representa la identidad detectada.</p>
    <button class="subtle-button" [disabled]="busy() || !token" (click)="connectToken()">Validar y conectar</button>
  </section>
}@else {
  <section class="setup-card">
    <h3>OAuth con URL HTTPS de retorno</h3>
    <p>Este método conserva el flujo existente y requiere una URL HTTPS propia registrada exactamente en Meta. La aplicación local no se expone a internet ni crea esa infraestructura.</p>
    <label>ID de aplicación<input autocomplete="off" [value]="appId" (input)="appId=$any($event.target).value"></label>
    <label>Secreto de aplicación<input type="password" autocomplete="new-password" [value]="secret" (input)="secret=$any($event.target).value"></label>
    <label>URL HTTPS de retorno registrada<input type="url" autocomplete="off" [value]="redirect" (input)="redirect=$any($event.target).value" placeholder="https://tu-dominio.example/retorno"></label>
    <button class="subtle-button" [disabled]="busy() || !appId || !secret || !redirect" (click)="configure()">Guardar aplicación</button>
    <p class="muted-note">Las credenciales se protegen con DPAPI. Reemplazar la aplicación OAuth desconecta las páginas autorizadas por ese flujo, no las conectadas mediante token directo.</p>
    @if(status()?.oauth_configured){<p>Retorno registrado: {{status()?.redirect_uri}}</p><button class="subtle-button" [disabled]="busy()" (click)="authorize()">Autorizar páginas</button>}
    @if(authUrl()){<p><a [href]="authUrl()" target="_blank" rel="noopener noreferrer">Abrir autorización de Meta ↗</a></p><p>Tras autorizar, copia la dirección completa de retorno desde el navegador y pégala aquí antes de diez minutos.</p>
    <label>Dirección de retorno<input type="password" autocomplete="off" [value]="callback" (input)="callback=$any($event.target).value"></label><button class="subtle-button" [disabled]="busy() || !callback" (click)="complete()">Verificar páginas</button>}
  </section>
}

<div class="page-list">
@for(page of status()?.pages||[];track page.page_id){
  <article class="page-card" [class.warning]="page.state!=='connected' || !page.publishing_ready">
    <div class="page-head"><div><strong>{{page.page_name}}</strong><small>{{page.page_id}}</small></div><span class="status-badge" [class.ok]="page.state==='connected' && page.publishing_ready">{{stateLabel(page.state)}}</span></div>
    <div class="connection-facts">
      <div><span>Método</span><strong>{{methodLabel(page.connection_method)}}</strong></div>
      <div><span>Aplicación Meta</span><strong>{{page.application_name || page.app_id || 'No informada'}}</strong></div>
      <div><span>Permisos</span><strong>{{page.scopes.length ? page.scopes.join(', ') : 'No informados'}}</strong></div>
      <div><span>Expiración del token</span><strong>{{expirationText(page.token_expires_at,page.token_expiration)}}</strong></div>
      <div><span>Expiración del acceso a datos</span><strong>{{expirationText(page.data_access_expires_at,page.data_access_expiration)}}</strong></div>
      <div><span>Publicación</span><strong>{{publishingText(page)}}</strong></div>
    </div>
    @if(page.last_check_error){<p class="form-error">Última validación: {{checkErrorLabel(page.last_check_error)}}</p>}
    <p class="muted-note">Una validación correcta no garantiza por sí sola la elegibilidad pública de Reels. Meta conserva sus requisitos, revisión y tareas de página.</p>
    <div class="page-actions">
      <button class="subtle-button" [disabled]="busy() || page.state==='disconnected'" (click)="pageAction(page.page_id,'validate')">Verificar</button>
      @if(page.connection_method==='page_token' && page.state!=='disconnected'){<button class="subtle-button" [disabled]="busy()" (click)="replaceToken(page)">Reemplazar token</button>}
      <button class="subtle-button" [disabled]="busy() || page.state==='disconnected'" (click)="pageAction(page.page_id,'disconnect')">Desconectar</button>
    </div>
  </article>
}@empty {<p class="muted-note">Aún no hay páginas conectadas.</p>}
</div>
@if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
</details>`,styles:[`
.facebook-setup{border-top:1px solid #102e34;padding:14px 0;color:#94adb3}
.facebook-setup summary{cursor:pointer;color:#00f5e5;font-weight:600}
.facebook-setup p{margin:12px 0}.facebook-setup a{color:#00f5e5;text-decoration:underline}
.method-switch{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0}
.method-switch button{padding:9px 13px;border:1px solid #16434a;border-radius:999px;background:#081b20;color:#94adb3;cursor:pointer}
.method-switch button.active{border-color:#00e5d4;background:linear-gradient(135deg,#102e34,#0c252b);color:#f0f7f8;box-shadow:0 0 18px #00e5d42b}
.setup-card{padding:16px;border:1px solid #16434a;border-radius:14px;background:linear-gradient(150deg,#081b20,#061114);box-shadow:inset 0 1px #ffffff08}
.setup-card h3{margin:0 0 12px;color:#f0f7f8;font-size:15px}.setup-card label,.facebook-setup label{display:grid;gap:8px;margin:14px 0;color:#94adb3}
.facebook-setup input{width:100%;padding:10px;background:#081b20;color:#f0f7f8;border:1px solid #16434a;border-radius:9px;min-width:0}
.credential-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.optional{color:#647f86;font-size:11px;font-weight:400}
.page-list{display:grid;gap:12px;margin-top:16px}.page-card{padding:15px;border:1px solid #16434a;border-radius:14px;background:#081b20;box-shadow:0 0 24px #00e5d412}
.page-card.warning{border-color:#725d36;background:#191810;box-shadow:none}
.page-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}.page-head>div{display:grid;gap:4px;min-width:0}
.page-head strong{color:#f0f7f8;overflow-wrap:anywhere}.page-head small{color:#94adb3;overflow-wrap:anywhere}
.status-badge{align-self:flex-start;padding:4px 9px;border:1px solid #7a643c;border-radius:999px;color:#f0c978;background:#211b0e;font-size:11px;white-space:nowrap}
.status-badge.ok{border-color:var(--success-border);color:var(--success-text);background:var(--success-bg)}
.connection-facts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 18px;margin:14px 0}
.connection-facts div{display:grid;gap:3px;min-width:0}.connection-facts span{color:#647f86;font-size:10px;text-transform:uppercase;letter-spacing:.06em}
.connection-facts strong{color:#f0f7f8;font-size:12px;font-weight:500;overflow-wrap:anywhere}
.page-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
@media(max-width:640px){.credential-grid,.connection-facts{grid-template-columns:1fr}.page-head{flex-direction:column}}
`]})
export class FacebookIntegrationComponent {
  private api=inject(Api);
  status=signal<FacebookStatus|null>(null);busy=signal(false);error=signal('');message=signal('');authUrl=signal('');
  method=signal<'page_token'|'oauth'>('page_token');replacingPage=signal<string|null>(null);
  token='';connectionAppId='';connectionSecret='';appId='';secret='';redirect='';callback='';

  constructor(){this.refresh();}
  refresh(){this.api.facebookStatus().subscribe({next:s=>this.status.set(s),error:()=>this.error.set('No se pudo consultar Facebook.')});}
  connectToken(){
    this.busy.set(true);this.error.set('');this.message.set('');
    const expected=this.replacingPage();
    this.api.facebookPageToken(this.token,this.connectionAppId||null,this.connectionSecret||null,expected).subscribe({
      next:s=>{this.token='';this.connectionSecret='';this.replacingPage.set(null);this.status.set(s);this.busy.set(false);this.message.set('Token validado y página conectada. No se requiere URL de retorno.');},
      error:()=>{this.token='';this.connectionSecret='';this.busy.set(false);this.error.set('Meta no pudo validar este token como una página válida. Revisa que sea un Page Access Token de la aplicación correcta.');}
    });
  }
  configure(){this.busy.set(true);this.error.set('');this.api.facebookCredentials(this.appId,this.secret,this.redirect).subscribe({next:()=>{this.appId='';this.secret='';this.redirect='';this.authUrl.set('');this.busy.set(false);this.message.set('Aplicación OAuth guardada.');this.refresh();},error:()=>{this.secret='';this.busy.set(false);this.error.set('No se pudo guardar la aplicación o la URL de retorno.');}});}
  authorize(){this.busy.set(true);this.error.set('');this.api.facebookAuthorize().subscribe({next:r=>{this.authUrl.set(r.authorization_url);this.busy.set(false);},error:()=>{this.busy.set(false);this.error.set('No se pudo iniciar la autorización OAuth.');}});}
  complete(){this.busy.set(true);this.error.set('');this.api.facebookCallback(this.callback).subscribe({next:s=>{this.callback='';this.authUrl.set('');this.status.set(s);this.busy.set(false);this.message.set('Páginas verificadas mediante OAuth.');},error:()=>{this.callback='';this.authUrl.set('');this.busy.set(false);this.error.set('No se pudo verificar la autorización. Inicia el proceso de nuevo.');}});}
  replaceToken(page:FacebookPage){this.method.set('page_token');this.replacingPage.set(page.page_id);this.token='';this.connectionSecret='';this.message.set('Pega el nuevo Page Access Token para '+page.page_name+'.');this.error.set('');}
  pageAction(id:string,action:'validate'|'disconnect'){this.busy.set(true);this.error.set('');this.api.facebookPage(id,action).subscribe({next:()=>{this.busy.set(false);this.message.set(action==='validate'?'Página verificada.':'Página desconectada localmente.');this.refresh();},error:(err)=>{this.busy.set(false);this.error.set(this.actionError(err,'No se pudo verificar o desconectar la página.'));this.refresh();}});}
  private actionError(err:unknown,fallback:string){const detail=(err as {error?:{detail?:unknown}}|null)?.error?.detail;return typeof detail==='string'&&detail?detail:fallback;}
  methodLabel(method:string){return method==='page_token'?'Token de página':'OAuth';}
  stateLabel(state:string){return ({connected:'Conectada',limited:'Permisos limitados',expired:'Token expirado',invalid:'Token inválido',disconnected:'Desconectada'} as Record<string,string>)[state]||state;}
  expirationText(value:string|null,state:string){if(!value)return state==='unknown'?'No informada; no se asume permanente':'No informada';const label=({valid:'Vigente',expiring:'Vence pronto',expired:'Vencida'} as Record<string,string>)[state]||state;return `${this.dateText(value)} · ${label}`;}
  dateText(value:string){try{return new Date(value).toLocaleString('es-CO',{dateStyle:'short',timeStyle:'short'});}catch{return value;}}
  publishingText(page:FacebookPage){if(page.state==='connected' && page.publishing_ready)return 'Disponible para publicación aprobada; Meta aún puede solicitar revisión o denegar el Reel';return 'No disponible hasta revalidar permisos y token';}
  checkErrorLabel(code:string){return ({temporary_api_error:'error temporal de Meta; se reintentará',token_expired:'token expirado',token_invalid:'token inválido',permissions_revoked:'permisos revocados',app_credentials_required:'faltan credenciales de la aplicación',data_access_expired:'acceso a datos expirado'} as Record<string,string>)[code]||'revisión requerida';}
}
