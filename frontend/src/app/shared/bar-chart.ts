import { Component, Input } from '@angular/core';
import { max, scaleLinear } from 'd3';

export interface BarDatum { label:string; value:number; tooltip?:string; }

@Component({selector:'vf-bar-chart',standalone:true,template:`
<div class="bar-chart-wrap" role="group" [attr.aria-label]="label">
  @if(currency){<div class="axis-unit">{{axisUnit}}</div>}
  <div class="bar-chart">
  <div class="bar-axis" aria-hidden="true"><span>{{axisValue(maximum)}}</span><span>{{axisValue(maximum / 2)}}</span><span>0</span></div>
  <div class="bar-scroll" tabindex="0" [attr.aria-label]="'Desplazar gráfica: '+label">
    <div class="bar-columns">
      @for(item of data;track $index){<div class="bar-column" tabindex="0" [title]="item.tooltip || item.label" [attr.aria-label]="(item.tooltip || item.label) + ': ' + formatValue(item.value)">
        <div class="bar-plot" aria-hidden="true"><div class="bar-vertical" [style.height.%]="height(item.value)"></div></div>
        <span class="bar-value">{{formatValue(item.value)}}</span><span class="bar-label">{{item.label}}</span>
      </div>}
    </div>
  </div>
</div></div>`})
export class BarChartComponent {
 @Input({required:true}) data:BarDatum[]=[];
 @Input({required:true}) label='';
 @Input() currency=false;
 get maximum(){return max(this.data,d=>d.value)||0;}
 get axisMultiplier(){return !this.currency || this.maximum===0 || this.maximum>=1 ? 1 : this.maximum>=0.01 ? 100 : 1000000;}
 get axisUnit(){return this.axisMultiplier===100 ? 'centavos USD' : this.axisMultiplier===1000000 ? 'µUSD' : 'USD';}
 height(value:number){return this.maximum>0?scaleLinear().domain([0,this.maximum]).range([0,100]).clamp(true)(value):0;}
 axisValue(value:number){return new Intl.NumberFormat('es-CO',{maximumFractionDigits:2}).format(value*this.axisMultiplier);}
 formatValue(value:number){return this.currency ? `USD ${value.toFixed(6)}` : `${value} escenas`;}
}
