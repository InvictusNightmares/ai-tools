const ESCAPES: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const escapeHtml = (text: string) => text.replace(/[&<>"']/g, (char) => ESCAPES[char]);

export interface Markup {
  readonly text: string;
}

type Value = Markup | string | number | boolean | null | undefined | readonly Value[];

const render = (value: Value): string => {
  if (value === null || value === undefined || value === false || value === true) return '';
  if (Array.isArray(value)) return value.map(render).join('');
  if (typeof value === 'object' && 'text' in value) return value.text;
  return escapeHtml(String(value));
};

export function html(strings: TemplateStringsArray, ...values: Value[]): Markup {
  return { text: strings.reduce((out, part, index) => out + part + (index < values.length ? render(values[index]) : ''), '') };
}
