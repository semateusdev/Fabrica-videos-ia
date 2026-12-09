import { Component } from '@angular/core';
import { YouTubeIntegrationComponent } from './youtube-integration';
import { FacebookIntegrationComponent } from './facebook-integration';
import { TikTokIntegrationComponent } from './tiktok-integration';

@Component({selector:'vf-integrations', standalone:true, imports:[YouTubeIntegrationComponent,FacebookIntegrationComponent,TikTokIntegrationComponent], template:`
<section class="panel info-panel integration-panel">
  <span class="eyebrow">CONEXIONES SEGURAS</span><h2>Integraciones</h2>
  <p>Autoriza solamente el acceso necesario para cada plataforma. Las credenciales se guardan de forma cifrada.</p>
  <p class="muted-note">La autorizaci?n de lectura no permite publicar. La carga y la gesti?n de programaciones requieren permisos adicionales expl?citos.</p>
  <vf-youtube-integration/><vf-facebook-integration/><vf-tiktok-integration/>
</section>`,styles:[`.integration-panel{margin-top:18px}`]})
export class IntegrationsComponent {}
