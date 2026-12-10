import { Component, input, inject, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { Api, PublicationPlatform } from '../core/api';
import { Project } from '../core/models';
import { IconComponent } from './icon';
@Component({selector:'vf-media-card',standalone:true,imports:[RouterLink,IconComponent],template:`
<a class="media-card" [routerLink]="['/estudio', project().channel, project().project]">
 @if(project().thumbnail){<img [src]="api.media(project().channel, project().project, project().thumbnail!)" alt="" loading="lazy">} @else {<div class="media-placeholder"><vf-icon name="film" [size]="32" /></div>}
 <span class="media-shade"></span><span class="media-copy"><strong>{{project().name || project().project}}</strong><small>{{channelName()}} · {{statusLabel(project().status)}}</small></span><span class="play-badge"><vf-icon name="play" [size]="17" /></span>
</a>
@if(project().status==='completed'){<div class="media-publish-actions"><button type="button" class="subtle-button" [disabled]="busy()" (click)="prepare()">Preparar publicación</button><button type="button" class="subtle-button" [disabled]="busy()" (click)="prepare('publish')">Publicar ahora</button><button type="button" class="subtle-button" [disabled]="busy()" (click)="prepare('schedule')">Programar publicación</button><a class="text-link" [routerLink]="['/publicaciones']" [queryParams]="{channel:project().channel,project:project().project}">Ver estado de publicaciones</a></div>
@if(message()){<p class="muted-note" role="status">{{message()}}</p>}}
`,styles:[`.media-publish-actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}.media-publish-actions .subtle-button{font-size:11px;padding:6px 9px}.media-publish-actions .text-link{font-size:11px}`]})
export class MediaCardComponent { project=input.required<Project>(); channelName=input(''); api=inject(Api); private router=inject(Router); busy=signal(false); message=signal(''); statusLabel(s:string|null){return s==='completed'?'Completado':s==='planned'?'Planificado':s==='created'?'Creado':s||'Sin estado';}
  private go(intent:string){this.router.navigate(['/publicaciones'],{queryParams:{channel:this.project().channel,project:this.project().project,intent}});}
  prepare(intent:'prepare'|'publish'|'schedule'='prepare'){
    this.busy.set(true);this.message.set('');
    this.api.channelDestinations(this.project().channel).subscribe({
      next:dest=>{
        const platforms=(Object.values(dest) as {platform:PublicationPlatform;preparable:boolean}[]).filter(d=>d.preparable).map(d=>d.platform);
        if(!platforms.length){this.busy.set(false);this.message.set('No hay plataformas listas en este canal. Conecta una cuenta o habilita la plataforma en Configuración.');return;}
        this.api.preparePublications({channel_id:this.project().channel,project_id:this.project().project,platforms}).subscribe({
          next:created=>{this.busy.set(false);if(intent==='prepare'){this.message.set(`Se prepararon ${created.length} borradores. Revisa y autoriza en Publicaciones.`);return;}this.go(intent);},
          error:e=>{this.busy.set(false);this.message.set(e.status===409?(e.error?.detail||'No se pudo preparar la publicación.'):'No se pudo preparar la publicación.');}
        });
      },
      error:()=>{this.busy.set(false);this.message.set('No se pudieron consultar las plataformas disponibles.');}
    });
  }
}
