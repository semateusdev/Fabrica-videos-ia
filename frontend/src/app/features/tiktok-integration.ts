import {Component,OnDestroy,inject,signal} from '@angular/core';
import {Api,TikTokAccount,TikTokAccountDetails,TikTokEnvironment,TikTokStatus,TikTokVideos} from '../core/api';

const DEFAULT_REDIRECT='http://127.0.0.1:8765/api/auth/tiktok/callback';
const DEFAULT_SCOPES=['user.info.basic','user.info.profile','user.info.stats','video.list','video.upload'];

@Component({selector:'vf-tiktok-integration',standalone:true,template:`
<details class="tiktok-setup"><summary>TikTok · conexión de cuenta</summary>
<p>Autorización oficial con Desktop Login Kit, OAuth 2.0 y PKCE. TikTok puede exigir revisión de la aplicación. La publicación final siempre se completa dentro de TikTok.</p>
<p class="muted-note">Sandbox y producción guardan credenciales independientes. Los secretos y tokens se cifran para tu usuario de Windows y nunca se muestran en la interfaz.</p>
<label>Entorno<select [value]="environment()" (change)="setEnvironment($any($event.target).value)">
<option value="sandbox">Sandbox · pruebas</option><option value="production">Producción</option></select></label>
@if(environmentStatus();as app){<p>Estado: {{app.configured?'aplicación configurada':'falta configurar la aplicación'}} · revisión {{app.revision}}</p>
<p class="redirect-line">URI de retorno registrada: <code>{{app.redirect_uri || app.default_redirect_uri}}</code></p>}
<label>Client Key<input autocomplete="off" [value]="key" (input)="key=$any($event.target).value"></label>
<label>Client Secret<input type="password" autocomplete="off" [value]="secret" (input)="secret=$any($event.target).value"></label>
<label>URI de retorno<input type="url" autocomplete="off" [value]="redirect" (input)="redirect=$any($event.target).value" [placeholder]="DEFAULT_REDIRECT"></label>
<fieldset class="scopes"><legend>Permisos solicitados</legend>
@for(scope of availableScopes();track scope){<label class="check"><input type="checkbox" [checked]="scopeEnabled(scope)" (change)="toggleScope(scope,$any($event.target).checked)"> {{scopeLabel(scope)}} <code>{{scope}}</code></label>}
<small>Solo se solicitan permisos configurados. TikTok puede conceder un subconjunto; la interfaz muestra lo realmente autorizado.</small></fieldset>
<div class="actions"><button class="subtle-button" [disabled]="busy() || !key || !secret || !scopes().length" (click)="configure()">Guardar aplicación</button>
@if(environmentStatus()?.configured){<button class="primary-button" [disabled]="busy()" (click)="connect()">Conectar cuenta de TikTok</button>}</div>
@if(authUrl()){<p><a [href]="authUrl()" target="_blank" rel="noopener noreferrer">Abrir autorización de TikTok ↗</a></p>
<p class="muted-note">La ventana de TikTok completa el retorno local automáticamente. Esta pantalla se actualizará al detectar la cuenta conectada.</p>
<details><summary>Si el navegador no completa la conexión</summary><p>Pega la dirección completa de retorno antes de diez minutos. No compartas ni guardes esa dirección.</p>
<label>Dirección de retorno recibida<input type="password" autocomplete="off" [value]="callback" (input)="callback=$any($event.target).value"></label>
<button class="subtle-button" [disabled]="busy() || !callback" (click)="complete()">Verificar autorización</button></details>}
@if(message()){<p class="notice" role="status">{{message()}}</p>}@if(error()){<p class="form-error" role="alert">{{error()}}</p>}
<div class="accounts">
@for(account of accounts();track account.environment+':'+account.open_id){<article class="account-card" [class.selected]="selectedKey()===accountKey(account)">
<div class="account-head"><div><span class="pill">{{environmentLabel(account.environment)}}</span><strong>{{account.display_name}}</strong><br><code>{{account.open_id}}</code></div><span class="status-dot" [class.online]="account.state==='connected'">{{stateLabel(account)}}</span></div>
<p>Permisos concedidos: {{permissions(account)}}</p>
@if(account.missing_scopes.length){<p class="muted-note">Permisos no concedidos: {{account.missing_scopes.join(', ')}}. La conexión se conserva y solo se habilitan las funciones disponibles.</p>}
<p class="muted-note">Capacidades: {{capabilities(account)}}</p>
<p class="muted-note">Token de acceso: {{tokenExpiry(account.access_expires_at)}} · Renovación: {{tokenExpiry(account.refresh_expires_at)}}</p>
<div class="actions"><button class="subtle-button" [disabled]="busy()" (click)="connect(account.environment)">Reconectar</button><button class="subtle-button" [disabled]="busy() || account.state!=='connected'" (click)="validate(account)">Verificar</button><button class="subtle-button" [disabled]="busy()" (click)="showDetails(account)">{{selectedKey()===accountKey(account)?'Ocultar información':'Ver Display API'}}</button><button class="subtle-button danger" [disabled]="busy() || account.state!=='connected'" (click)="disconnect(account)">Desconectar</button></div>
@if(selectedKey()===accountKey(account) && details();as detail){<div class="display-panel">
@if(detail.display_available){<p><strong>Biografía:</strong> {{detail.account.profile['bio_description'] || 'No disponible'}}</p><p><strong>Verificada:</strong> {{detail.account.profile['is_verified'] ? 'Sí' : 'No'}} · <strong>Seguidores:</strong> {{value(detail.account.statistics['follower_count'])}} · <strong>Me gusta:</strong> {{value(detail.account.statistics['likes_count'])}} · <strong>Videos:</strong> {{value(detail.account.statistics['video_count'])}}</p>}@else{<p class="muted-note">Display API no disponible: {{reasonLabel(detail.reason)}}. Los permisos concedidos y el estado local siguen visibles.</p>}
@if(videos();as listed){@if(listed.available && listed.videos.length){<h4>Videos publicados</h4>@for(video of listed.videos;track video.id||video.share_url){<div class="video-line"><span>{{video.title || video.video_description || 'Video sin título'}}<br>{{value(video.view_count)}} vistas · {{value(video.like_count)}} me gusta</span>@if(video.share_url){<a [href]="video.share_url" target="_blank" rel="noopener noreferrer">Abrir en TikTok ↗</a>}</div>}}@else if(listed.available){<p class="muted-note">No hay videos publicados disponibles.</p>}@else{<p class="muted-note">Videos no disponibles: {{reasonLabel(listed.reason)}}.</p>}}
<p class="muted-note">La lista de videos y estadísticas depende de los permisos 'video.list', 'user.info.profile' y 'user.info.stats'. No se inventan métricas faltantes.</p>
</div>}
</article>}
@if(!accounts().length){<p class="muted-note">Aún no hay cuentas de TikTok conectadas.</p>}
</div>
</details>`,styles:[`.tiktok-setup{border-top:1px solid #102e34;padding:14px 0}.tiktok-setup summary{cursor:pointer;color:#00f5e5;font-weight:600}.tiktok-setup p{margin:12px 0}.tiktok-setup a{color:#00f5e5;text-decoration:underline}.tiktok-setup label{display:grid;gap:8px;margin:14px 0;color:#94adb3}.tiktok-setup input:not([type=checkbox]),.tiktok-setup select{width:100%;padding:10px;background:#081b20;color:#f0f7f8;border:1px solid #16434a;border-radius:9px}.redirect-line code{word-break:break-all;color:#00e5d4}.scopes{border:1px solid #16434a;border-radius:12px;padding:10px 14px;margin:16px 0;color:#94adb3}.scopes legend{color:#00e5d4;padding:0 6px}.scopes .check{display:flex;align-items:center;gap:9px;margin:8px 0}.scopes .check input{width:auto;min-height:0}.scopes code{color:#94adb3;font-size:.82rem}.actions{display:flex;flex-wrap:wrap;gap:10px;margin:12px 0}.primary-button{padding:10px 16px;border:1px solid #00b8aa;border-radius:10px;background:#0c252b;color:#00f5e5;font-weight:700;cursor:pointer}.primary-button:disabled,.subtle-button:disabled{opacity:.55;cursor:not-allowed}.accounts{display:grid;gap:14px;margin-top:18px}.account-card{border:1px solid #16434a;border-radius:14px;padding:14px;background:#061114}.account-card.selected{border-color:#00b8aa;box-shadow:0 0 24px #00e5d41f}.account-head{display:flex;justify-content:space-between;gap:14px;align-items:flex-start}.pill{display:inline-block;margin-right:8px;padding:2px 8px;border:1px solid #16434a;border-radius:99px;color:#00e5d4;font-size:.75rem;text-transform:uppercase}.status-dot{color:#d7a66c;font-weight:600;white-space:nowrap}.status-dot.online{color:var(--success)}.display-panel{margin-top:14px;padding:12px;border-top:1px solid #16434a}.display-panel h4{margin:12px 0 6px;color:#00f5e5}.video-line{display:flex;justify-content:space-between;gap:12px;border-top:1px solid #102e34;padding:9px 0}.danger{color:#f3b6a8;border-color:#6d3f36}.muted-note{color:#94adb3}`]})
export class TikTokIntegrationComponent implements OnDestroy {
 private api=inject(Api);
 readonly DEFAULT_REDIRECT=DEFAULT_REDIRECT;
 status=signal<TikTokStatus|null>(null);busy=signal(false);error=signal('');message=signal('');authUrl=signal('');
 environment=signal<TikTokEnvironment>('sandbox');scopes=signal<string[]>([...DEFAULT_SCOPES]);selectedKey=signal('');
 details=signal<TikTokAccountDetails|null>(null);videos=signal<TikTokVideos|null>(null);
 key='';secret='';redirect=DEFAULT_REDIRECT;callback='';
 private initialized=false;private poll:ReturnType<typeof setInterval>|null=null;

 constructor(){this.refresh();}
 ngOnDestroy(){this.stopPolling();}
 environmentStatus(){return this.status()?.environments[this.environment()]||null;}
 accounts(){return this.status()?.accounts||[];}
 availableScopes(){return this.environmentStatus()?.supported_scopes||DEFAULT_SCOPES;}
 refresh(silent=false){this.api.tiktokStatus().subscribe({next:s=>{this.status.set(s);if(!this.initialized){this.initialized=true;this.environment.set(s.environment);this.syncEnvironment();}else if(silent)this.checkPoll(s);},error:()=>{if(!silent)this.error.set('No se pudo consultar TikTok.');}});}
 setEnvironment(value:string){const next=value==='production'?'production':'sandbox';this.environment.set(next);this.authUrl.set('');this.stopPolling();this.syncEnvironment();}
 private syncEnvironment(){const app=this.environmentStatus();this.redirect=app?.redirect_uri||app?.default_redirect_uri||DEFAULT_REDIRECT;const values=app?.scopes||DEFAULT_SCOPES;this.scopes.set(values.filter(value=>DEFAULT_SCOPES.includes(value)));}
 scopeEnabled(value:string){return this.scopes().includes(value);}
 toggleScope(value:string,enabled:boolean){const current=this.scopes();this.scopes.set(enabled?[...new Set([...current,value])]:current.filter(item=>item!==value));}
 scopeLabel(value:string){return ({'user.info.basic':'Identidad básica','user.info.profile':'Perfil público','user.info.stats':'Estadísticas','video.list':'Videos publicados','video.upload':'Carga de borrador'} as Record<string,string>)[value]||value;}
 configure(){this.busy.set(true);this.error.set('');this.message.set('');this.api.tiktokCredentials(this.environment(),this.key,this.secret,this.redirect,this.scopes()).subscribe({next:r=>{this.key='';this.secret='';this.redirect=r.redirect_uri;this.authUrl.set('');this.busy.set(false);this.message.set('Aplicación de TikTok guardada para '+this.environmentLabel(r.environment)+'.');this.refresh();},error:e=>{this.secret='';this.busy.set(false);const detail=e?.error?.detail;this.error.set(typeof detail==='string'?detail:'No se pudo guardar la aplicación, los permisos o la URI de retorno.');}});}
 connect(environment: TikTokEnvironment=this.environment()){this.environment.set(environment);this.syncEnvironment();this.busy.set(true);this.error.set('');this.message.set('');this.api.tiktokAuthorize(environment).subscribe({next:r=>{this.authUrl.set(r.authorization_url);this.busy.set(false);this.message.set('Autorización iniciada en '+this.environmentLabel(r.environment)+'. Completa la ventana de TikTok.');this.startPolling();this.open(r.authorization_url);},error:()=>{this.busy.set(false);this.error.set('No se pudo iniciar la autorización de TikTok. Revisa las credenciales del entorno.');}});}
 private open(url:string){try{if(typeof window!=='undefined'&&typeof window.open==='function')window.open(url,'_blank','noopener,noreferrer');}catch{}}
 private startPolling(){this.stopPolling();const before=this.accounts().filter(account=>account.state==='connected').length;let attempts=0;this.poll=setInterval(()=>{attempts+=1;if(attempts>100){this.stopPolling();return;}this.api.tiktokStatus().subscribe({next:s=>{this.status.set(s);if(s.accounts.filter(account=>account.state==='connected').length>before){this.stopPolling();this.authUrl.set('');this.message.set('Cuenta de TikTok conectada.');}},error:()=>{}});},3000);}
 private checkPoll(status:TikTokStatus){if(this.authUrl()&&status.accounts.some(account=>account.state==='connected')){this.stopPolling();this.authUrl.set('');this.message.set('Cuenta de TikTok conectada.');}}
 private stopPolling(){if(this.poll!==null){clearInterval(this.poll);this.poll=null;}}
 complete(){this.busy.set(true);this.error.set('');this.api.tiktokCallback(this.callback).subscribe({next:s=>{this.callback='';this.authUrl.set('');this.status.set(s);this.stopPolling();this.busy.set(false);this.message.set('Cuenta de TikTok verificada.');},error:()=>{this.callback='';this.authUrl.set('');this.stopPolling();this.busy.set(false);this.error.set('No se pudo verificar la autorización. Inicia el proceso de nuevo.');}});}
 validate(account:TikTokAccount){this.busy.set(true);this.error.set('');this.api.tiktokAccount(account.open_id,'validate',account.environment).subscribe({next:result=>{if('accounts'in result){this.status.set(result);const validation=result.validation;this.message.set(validation?.ok?'Cuenta verificada con Display API.':'La cuenta sigue conectada, pero Display API no confirmó el perfil: '+this.reasonLabel(validation?.reason||null)+'.');}this.busy.set(false);this.refresh();},error:()=>{this.busy.set(false);this.error.set('No se pudo verificar la cuenta de TikTok.');}});}
 disconnect(account:TikTokAccount){this.busy.set(true);this.error.set('');this.api.tiktokAccount(account.open_id,'disconnect',account.environment).subscribe({next:result=>{const note='revocation'in result?result.revocation:null;this.busy.set(false);this.message.set(note==='confirmed'?'Cuenta desconectada y autorización revocada en TikTok.':note==='unconfirmed'?'Cuenta desconectada localmente; la revocación remota no se pudo confirmar.':'Cuenta desconectada localmente.');this.selectedKey.set('');this.refresh();},error:()=>{this.busy.set(false);this.error.set('No se pudo desconectar la cuenta de TikTok.');}});}
 showDetails(account:TikTokAccount){const key=this.accountKey(account);if(this.selectedKey()===key){this.selectedKey.set('');return;}this.selectedKey.set(key);this.details.set(null);this.videos.set(null);this.api.tiktokAccountDetails(account.open_id,account.environment).subscribe({next:d=>{this.details.set(d);this.loadVideos(account);},error:()=>this.error.set('No se pudo consultar la información de la cuenta.')});}
 private loadVideos(account:TikTokAccount){this.api.tiktokVideos(account.open_id,account.environment).subscribe({next:v=>this.videos.set(v),error:()=>this.videos.set({available:false,reason:'api_unavailable',videos:[],cursor:0,has_more:false})});}
 accountKey(account:TikTokAccount){return account.environment+':'+account.open_id;}
 environmentLabel(value:string){return value==='production'?'Producción':'Sandbox';}
 stateLabel(account:TikTokAccount){if(account.state!=='connected')return 'Desconectada';return ({active:'Token activo',expiring:'Token por renovar',access_expired:'Access expirado; se renovará al usar',reconnect_required:'Reautorización requerida'} as Record<string,string>)[account.token_state]||account.token_state;}
 permissions(account:TikTokAccount){return account.scopes.length?account.scopes.map(scope=>this.scopeLabel(scope)).join(', '):'Ninguno';}
 capabilities(account:TikTokAccount){const labels=[account.capabilities.account_information?'información':null,account.capabilities.profile?'perfil':null,account.capabilities.statistics?'estadísticas':null,account.capabilities.published_videos?'videos publicados':null,account.capabilities.inbox_upload?'carga de borrador':null,'publicación manual'].filter(Boolean);return labels.join(', ');}
 tokenExpiry(value:string|null){if(!value)return 'sin fecha';try{return new Intl.DateTimeFormat('es-CO',{dateStyle:'medium',timeStyle:'short'}).format(new Date(value));}catch{return 'fecha no disponible';}}
 reasonLabel(value:string|null){return ({permission_missing:'permiso no concedido',not_connected:'cuenta desconectada',scope_not_authorized:'permiso no autorizado',access_token_invalid:'token no válido',network_error:'error de red',api_unavailable:'servicio no disponible',invalid_response:'respuesta inválida',display_unavailable:'datos no disponibles',refresh_expired:'autorización expirada' } as Record<string,string>)[value||'']||'no disponible';}
 value(value:number|undefined){return value===undefined||value===null?'sin dato':String(value);}
}
