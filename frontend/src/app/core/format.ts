export function formatDuration(value?: number | null): string {
  if (value == null || !Number.isFinite(value) || value < 0) return '—';
  const total = Math.round(value);
  if (total < 60) return `${total} s`;
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  if (minutes < 60) return `${minutes} min ${seconds.toString().padStart(2, '0')} s`;
  const hours = Math.floor(minutes / 60);
  return `${hours} h ${(minutes % 60).toString().padStart(2, '0')} min`;
}
