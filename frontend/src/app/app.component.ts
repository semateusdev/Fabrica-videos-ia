import { Component, inject, OnDestroy, OnInit } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { FactoryStore } from './core/store';
import { IconComponent } from './shared/icon';
import { CdkMenuModule } from '@angular/cdk/menu';
import { Monitor } from './core/monitor';
@Component({selector:'app-root',standalone:true,imports:[RouterOutlet,RouterLink,RouterLinkActive,IconComponent,CdkMenuModule],template:`
<div class="app-shell">
 <aside class="rail" aria-label="Navegación principal"><a routerLink="/" class="brand-mark" aria-label="AI Video Factory, inicio"><vf-icon name="play" [size]="28" /></a>
 <nav cdkMenu aria-label="Secciones">@for(item of nav;track item.path){<a cdkMenuItem [routerLink]="item.path" routerLinkActive="active" [routerLinkActiveOptions]="{exact:item.path==='/'}" [attr.aria-label]="item.label" [title]="item.label"><vf-icon [name]="item.icon" [size]="23" /><span>{{item.label}}</span></a>}</nav></aside>
 <div class="page-shell"><header class="topbar"><a class="brand" routerLink="/"><strong><em>AI</em> Video Factory</strong><small>ESTUDIO CREATIVO CON IA</small></a><div class="top-actions"><span class="engine-pill"><i [class.online]="store.online()"></i>{{store.online()?'Motor local activo':'Motor desconectado'}}</span><a routerLink="/configuracion" class="icon-button" aria-label="Estado del sistema" title="Estado del sistema"><vf-icon name="monitor" /></a><a routerLink="/produccion" class="icon-button notification" aria-label="Notificaciones de producción" title="Producción"><vf-icon name="bell" />@if(store.activeJobs().length){<b></b>}</a></div></header>
 @if(!store.online() && !store.loading()){<div class="offline" role="status">Motor local desconectado. <button (click)="store.refresh()">Reintentar conexión</button></div>}
 <main><router-outlet /></main></div>
</div>`})
export class AppComponent implements OnInit,OnDestroy {
 store=inject(FactoryStore); private monitor=inject(Monitor); private timer?:ReturnType<typeof setInterval>;
 nav=[{path:'/',label:'Inicio',icon:'house'},{path:'/estudio',label:'Estudio',icon:'studio'},{path:'/canales',label:'Canales',icon:'channels'},{path:'/produccion',label:'Producción',icon:'production'},{path:'/publicaciones',label:'Publicaciones',icon:'send'},{path:'/biblioteca',label:'Biblioteca',icon:'library'},{path:'/recursos',label:'Recursos',icon:'resources'},{path:'/estadisticas',label:'Estadísticas',icon:'statistics'},{path:'/configuracion',label:'Configuración',icon:'settings'}] as const;
 ngOnInit(){this.store.refresh();this.timer=setInterval(()=>this.store.ping(),15000);}
 ngOnDestroy(){clearInterval(this.timer);}
}
