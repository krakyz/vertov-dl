export const WORKSPACE_KEY = 'vertovdl-workspace-v1';
export type Workspace = {
  version: 1; values: string[]; savedBatch: string[]; batch: boolean; advanced: boolean;
  quality: string; entries: {url: string; probeId?: string; downloadId?: string}[];
  pendingDownloads: string[]; dispatchedDownloads: string[];
};
const validId = (value: unknown): value is string => typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
export function writeWorkspace(data: Workspace, activeIds: Set<string>): string {
  const current = new Set([...data.values, ...data.savedBatch]);
  const relevant = (entry: Workspace['entries'][number]) => current.has(entry.url) || activeIds.has(entry.downloadId || '') || activeIds.has(entry.probeId || '');
  const entries = data.entries.slice().reverse().sort((a,b) => Number(relevant(b)) - Number(relevant(a)));
  const result = {...data, entries: [] as Workspace['entries'], dispatchedDownloads: data.dispatchedDownloads.slice(-1000), pendingDownloads: data.pendingDownloads.slice(-1000)};
  // Keep current input even when escaped drafts alone fill the storage budget.
  while (JSON.stringify(result).length > 256000 && result.dispatchedDownloads.length) result.dispatchedDownloads.splice(0,100);
  while (JSON.stringify(result).length > 256000 && result.savedBatch.length) result.savedBatch = result.savedBatch.slice(0,-1);
  let size = JSON.stringify(result).length;
  for (const entry of entries) {
    const cost = JSON.stringify(entry).length + 1;
    if (result.entries.length >= 1000 || size + cost > 256000) break;
    result.entries.push(entry);
    size += cost;
  }
  return JSON.stringify(result);
}
export function readWorkspace(raw: string | null): Workspace | undefined {
  if (!raw || raw.length > 1024000) return;
  try {
    const data = JSON.parse(raw);
    if (data.version !== 1 || !Array.isArray(data.values) || !Array.isArray(data.entries)) return;
    const strings = (items: unknown) => Array.isArray(items) ? items.filter((v): v is string => typeof v === 'string' && v.length <= 4096).slice(0, 21) : [];
    const values = strings(data.values);
    if (values.filter(value => value.trim()).length > 20) return;
    return {
      version: 1, values: values.length ? values : [''], savedBatch: strings(data.savedBatch),
      batch: data.batch === true, advanced: data.advanced === true,
      quality: ['best', '1080', '720', '360'].includes(data.quality) ? data.quality : 'best',
      entries: data.entries.slice(0, 1000).filter((item: any) => item && typeof item.url === 'string' && item.url.length <= 4096)
        .map((item: any) => ({url:item.url, probeId:validId(item.probeId) ? item.probeId : undefined, downloadId:validId(item.downloadId) ? item.downloadId : undefined})),
      dispatchedDownloads: Array.isArray(data.dispatchedDownloads) ? data.dispatchedDownloads.filter(validId).slice(-1000) : [],
      pendingDownloads: Array.isArray(data.pendingDownloads) ? data.pendingDownloads.filter(validId).slice(0, 1000) : [],
    };
  } catch { return; }
}
