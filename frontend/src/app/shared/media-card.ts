import { Component, input, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../core/api';
import { Project } from '../core/models';
import { IconComponent } from './icon';
@Component({selector:'vf-media-card',standalone:true,imports:[RouterLink,IconComponent],template:`
<a class="media-card" [routerLink]="['/estudio', project().channel, project().project]">
 @if(project().thumbnail){<img [src]="api.media(project().channel, project().project, project().thumbnail!)" alt="" loading="lazy">} @else {<div class="media-placeholder"><vf-icon name="film" [size]="32" /></div>}
 <span class="media-shade"></span><span class="media-copy"><strong>{{project().name || project().project}}</strong><small>{{channelName()}} · {{statusLabel(project().status)}}</small></span><span class="play-badge"><vf-icon name="play" [size]="17" /></span>
</a>`})
export class MediaCardComponent { project=input.required<Project>(); channelName=input(''); api=inject(Api); statusLabel(s:string|null){return s==='completed'?'Completado':s==='planned'?'Planificado':s==='created'?'Creado':s||'Sin estado';} }
