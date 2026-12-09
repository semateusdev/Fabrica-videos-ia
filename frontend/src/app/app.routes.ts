import { Routes } from '@angular/router';
export const routes: Routes = [
 {path:'',loadComponent:()=>import('./features/home').then(m=>m.HomeComponent)},
 {path:'canales',canDeactivate:[(component:{canLeave:()=>boolean})=>component.canLeave()],loadComponent:()=>import('./features/channels').then(m=>m.ChannelsComponent)},
 {path:'produccion',loadComponent:()=>import('./features/production').then(m=>m.ProductionComponent)},
 {path:'publicaciones',loadComponent:()=>import('./features/publications').then(m=>m.PublicationsComponent)},
 {path:'biblioteca',loadComponent:()=>import('./features/library').then(m=>m.LibraryComponent)},
 {path:'estudio',loadComponent:()=>import('./features/studio').then(m=>m.StudioComponent)},
 {path:'estudio/:channel/:project',loadComponent:()=>import('./features/studio').then(m=>m.StudioComponent)},
 {path:'recursos',data:{section:'recursos'},loadComponent:()=>import('./features/info').then(m=>m.InfoComponent)},
 {path:'estadisticas',data:{section:'estadisticas'},loadComponent:()=>import('./features/info').then(m=>m.InfoComponent)},
 {path:'configuracion',data:{section:'configuracion'},loadComponent:()=>import('./features/info').then(m=>m.InfoComponent)},
 {path:'**',redirectTo:''},
];
