import { Routes } from '@angular/router';
export const routes: Routes = [
 {path:'',loadComponent:()=>import('./features/home').then(m=>m.HomeComponent)},
 {path:'canales',loadComponent:()=>import('./features/channels').then(m=>m.ChannelsComponent)},
 {path:'produccion',loadComponent:()=>import('./features/production').then(m=>m.ProductionComponent)},
 {path:'biblioteca',loadComponent:()=>import('./features/library').then(m=>m.LibraryComponent)},
 {path:'estudio',loadComponent:()=>import('./features/studio').then(m=>m.StudioComponent)},
 {path:'estudio/:channel/:project',loadComponent:()=>import('./features/studio').then(m=>m.StudioComponent)},
 {path:':section',loadComponent:()=>import('./features/info').then(m=>m.InfoComponent)},
];
