import { request, StaleRequest } from './api';
import { element, node } from './dom';

type Tool = {
  name: string; version?: string; latest?: string; previous?: string;
  ejs?: string; latest_ejs?: string; auto: boolean; update: boolean; error?: string;
};
type Snapshot = { busy: string | null; items: Tool[] };
const titles: Record<string,string> = {'yt-dlp':'yt-dlp + EJS', deno:'Deno', ffmpeg:'FFmpeg + FFprobe'};
const check = element<HTMLButtonElement>('tools-check');
const status = element('tools-status');
const list = element('tools-list');
let timer: ReturnType<typeof setTimeout>;
let generation = 0;
let report: (error: unknown) => void;

export function showTools(visible: boolean, failure: (error: unknown) => void) {
  generation++;
  clearTimeout(timer);
  report = failure;
  list.replaceChildren();
  status.textContent = '';
  if (visible) void refresh();
}

check.onclick = () => void refresh('/all/check');

async function refresh(action = '') {
  const epoch = ++generation;
  clearTimeout(timer);
  check.disabled = true;
  list.inert = true;
  try {
    const data = await request<Snapshot>('/tools'+action, action ? 'POST' : 'GET');
    if (epoch !== generation) return;
    const busy = Boolean(data.busy);
    status.textContent = busy ? 'Выполняется операция…' : '';
    list.replaceChildren(...data.items.map(item => {
      const row = node('article');
      const info = node('div');
      info.append(node('h3', titles[item.name]));
      const version = item.version ? item.version + (item.ejs ? ' / '+item.ejs : '') : 'Не установлено';
      info.append(node('p',version,'muted'));
      if (item.update && item.latest) info.append(node('p','Доступно '+item.latest+(item.latest_ejs?' / '+item.latest_ejs:''),'tool-update'));
      if (item.error) info.append(node('p',item.error,'failure'));
      const actions = node('div',undefined,'tool-actions');
      const toggle = node('label');
      const box = node('input');
      box.type = 'checkbox';
      box.checked = item.auto;
      box.disabled = busy;
      box.onchange = () => void refresh('/'+item.name+'/toggle');
      toggle.append(box,' Автообновление');
      actions.append(toggle);
      const button = (text:string, command:string) => {
        const control = node('button', text,'inline-action');
        control.disabled = busy;
        control.onclick = () => void refresh('/'+item.name+'/'+command);
        actions.append(control);
      };
      if (item.previous) button('Откатить до '+item.previous,'rollback');
      if (!item.version || item.update) button(item.version ? 'Обновить' : 'Установить','install');
      if (data.busy === item.name) row.classList.add('working');
      row.append(info, actions);
      return row;
    }));
    check.disabled = busy;
    if (busy) timer = setTimeout(()=>void refresh(),1500);
  } catch (error) {
    if (epoch !== generation || error instanceof StaleRequest) return;
    check.disabled = false;
    status.textContent = (error as Error).message;
    report(error);
  } finally {
    if (epoch === generation) list.inert = false;
  }
}
