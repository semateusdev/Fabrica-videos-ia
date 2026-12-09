import { BarChartComponent } from './bar-chart';

describe('bar chart axis', () => {
  it('uses at most two decimals and keeps small USD values legible', () => {
    const chart=new BarChartComponent();
    chart.currency=true;
    chart.data=[{label:'A',value:0.00012345}];
    expect(chart.axisUnit).toBe('µUSD');
    expect(chart.axisValue(chart.maximum)).toBe('123,45');
    chart.data=[{label:'A',value:0.123456}];
    expect(chart.axisUnit).toBe('centavos USD');
    expect(chart.axisValue(chart.maximum)).toBe('12,35');
    chart.data=[{label:'A',value:2.3456}];
    expect(chart.axisUnit).toBe('USD');
    expect(chart.axisValue(chart.maximum)).toBe('2,35');
  });
});
