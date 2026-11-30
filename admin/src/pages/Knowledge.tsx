import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, del, get, post } from '../api/client'
import { useAction, useBranches } from '../api/hooks'
import type { Chunk, Conflict, KnowledgeDocument, SearchResult } from '../api/types'
import { useAuth } from '../lib/auth'
import { bytes, dateTime } from '../lib/format'
import { Badge, Button, Card, Empty, ErrorBox, Input, Modal, PageHeader, Select, Spinner, Tabs } from '../ui'

const STATUS: Record<KnowledgeDocument['status'], { label: string; color: 'gray' | 'yellow' | 'green' | 'red' }> = {
  pending: { label: 'En cola', color: 'gray' }, processing: { label: 'Procesando', color: 'yellow' },
  ready: { label: 'Indexado', color: 'green' }, failed: { label: 'Error', color: 'red' },
}
const ACCEPT = '.pdf,.docx,.xlsx,.xls,.csv,.txt,.md,.png,.jpg,.jpeg,.webp,.tif,.tiff'
const KIND_LABEL = { price_mismatch: 'Precio distinto', duration_mismatch: 'Duración distinta' }

type Tab = 'docs' | 'conflicts' | 'search'

export default function Knowledge() {
  const { isCompanyAdmin } = useAuth()
  const [tab, setTab] = useState<Tab>('docs')
  const status = useQuery({ queryKey: ['knowledge', 'status'], queryFn: () => get<{ embedding_provider: string; embedding_model: string;
    catalog_chunks: number; document_chunks: number; open_conflicts: number }>('/admin/knowledge/status') })
  const sync = useAction(() => post('/admin/knowledge/catalog/sync'), { success: 'Sincronización del catálogo en cola', invalidate: [['knowledge']] })
  const s = status.data
  return (
    <>
      <PageHeader title="Base de conocimiento"
        subtitle="Documentos que la asistente usa para responder. Los precios y horarios siempre salen de la base de datos; si un documento los contradice, esa frase no se usa."
        actions={isCompanyAdmin && <Button variant="secondary" onClick={() => sync.mutate(undefined)}>Sincronizar catálogo</Button>} />
      {s && (
        <p className="mb-4 text-sm text-gray-500">
          {s.catalog_chunks} fragmentos del catálogo · {s.document_chunks} fragmentos de documentos · modelo {s.embedding_model}
          {s.open_conflicts > 0 && <> · <Badge color="red">{s.open_conflicts} conflictos</Badge></>}
        </p>
      )}
      <Tabs<Tab> value={tab} onChange={setTab} tabs={[{ id: 'docs', label: 'Documentos' },
        { id: 'conflicts', label: `Conflictos${s?.open_conflicts ? ` (${s.open_conflicts})` : ''}` }, { id: 'search', label: 'Probar búsqueda' }]} />
      {tab === 'docs' && <Documents />}
      {tab === 'conflicts' && <Conflicts />}
      {tab === 'search' && <SearchTester />}
    </>
  )
}

function Documents() {
  const { isCompanyAdmin, company } = useAuth()
  const branches = useBranches()
  const [open, setOpen] = useState<string | null>(null)
  const qc = useQueryClient()
  const docs = useQuery({
    queryKey: ['knowledge', 'documents'], queryFn: () => get<KnowledgeDocument[]>('/admin/knowledge/documents'),
    refetchInterval: (q) => (q.state.data?.some((d) => d.status === 'pending' || d.status === 'processing') ? 2000 : false),
  })
  // When a document finishes processing, refresh counters (chunks, conflicts) shown elsewhere.
  const signature = docs.data?.map((d) => `${d.id}:${d.status}:${d.conflict_count}`).join('|')
  useEffect(() => {
    if (signature === undefined) return
    void qc.invalidateQueries({ queryKey: ['knowledge', 'status'] })
    void qc.invalidateQueries({ queryKey: ['conflicts'] })
  }, [signature, qc])
  return (
    <div className="space-y-4">
      {isCompanyAdmin && <Uploader branches={branches.data?.map((b) => ({ value: b.id, label: b.name })) ?? []} />}
      <Card>
        {docs.isLoading ? <Spinner /> : docs.data?.length === 0 ? <Empty>Aún no hay documentos. Sube fichas de servicios, políticas, cuidados o preguntas frecuentes.</Empty> : (
          <ul className="divide-y">
            {docs.data?.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div>
                  <p className="font-medium text-gray-900">{d.title}</p>
                  <p className="text-xs text-gray-500">{d.filename} · {bytes(d.size_bytes)} · {dateTime(d.created_at, company?.timezone)}
                    {d.extraction_info?.ocr_pages?.length ? ` · OCR en ${d.extraction_info.ocr_pages.length} pág.` : ''}</p>
                  {d.error && <p className="text-xs text-red-600">{d.error}</p>}
                </div>
                <div className="flex items-center gap-2">
                  <Badge color={STATUS[d.status].color}>{STATUS[d.status].label}</Badge>
                  {d.status === 'ready' && <Badge color="gray">{d.chunk_count} fragmentos</Badge>}
                  {d.conflict_count > 0 && <Badge color="red">{d.conflict_count} conflictos</Badge>}
                  {!!d.extraction_info?.warnings?.length && <Badge color="yellow">Revisar</Badge>}
                  <Button size="sm" variant="secondary" onClick={() => setOpen(d.id)}>Ver</Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {open && <DocumentDetail id={open} onClose={() => setOpen(null)} />}
    </div>
  )
}

function Uploader({ branches }: { branches: { value: string; label: string }[] }) {
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [branch, setBranch] = useState('')
  const [drag, setDrag] = useState(false)
  const upload = useAction(() => {
    const form = new FormData()
    form.append('file', file!)
    if (title) form.append('title', title)
    if (branch) form.append('branch_id', branch)
    return api<KnowledgeDocument>('POST', '/admin/knowledge/documents', { form })
  }, { success: 'Documento subido: se está procesando', invalidate: [['knowledge']], onSuccess: () => { setFile(null); setTitle('') } })
  return (
    <Card title="Subir documento">
      <div onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); setFile(e.dataTransfer.files[0] ?? null) }}
        className={`flex flex-col items-center justify-center rounded-lg border-2 border-dashed p-6 text-sm ${drag ? 'border-brand-500 bg-brand-50' : 'border-gray-300'}`}>
        <p className="text-gray-600">{file ? <strong>{file.name}</strong> : 'Arrastra un archivo aquí o'}</p>
        <Button size="sm" variant="secondary" className="mt-2" onClick={() => input.current?.click()}>Elegir archivo</Button>
        <input ref={input} type="file" accept={ACCEPT} className="hidden" aria-label="Archivo" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <p className="mt-2 text-xs text-gray-500">PDF (también escaneados), Word, Excel, CSV, texto o fotos (PNG/JPG). Máx. 15 MB.</p>
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        <Input label="Título" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="ej. Guía de cuidados" />
        <Select label="Aplica a" value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="Todas las sucursales" options={branches} />
        <div className="flex items-end"><Button disabled={!file || upload.isPending} onClick={() => upload.mutate(undefined)}>{upload.isPending ? 'Subiendo…' : 'Subir'}</Button></div>
      </div>
    </Card>
  )
}

function DocumentDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const { isCompanyAdmin } = useAuth()
  const replaceInput = useRef<HTMLInputElement>(null)
  const doc = useQuery({ queryKey: ['knowledge', 'document', id],
    queryFn: () => get<KnowledgeDocument & { chunks: Chunk[]; conflicts: Conflict[] }>(`/admin/knowledge/documents/${id}`),
    refetchInterval: (q) => (q.state.data && ['pending', 'processing'].includes(q.state.data.status) ? 2000 : false) })
  const inv = { invalidate: [['knowledge']] }
  const reprocess = useAction(() => post(`/admin/knowledge/documents/${id}/reprocess`), { success: 'Reprocesando', ...inv })
  const remove = useAction(() => del(`/admin/knowledge/documents/${id}`), { success: 'Documento eliminado', ...inv, onSuccess: onClose })
  const replace = useAction((file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api('PUT', `/admin/knowledge/documents/${id}/file`, { form })
  }, { success: 'Nueva versión subida', ...inv })
  const ignore = useAction((cid: string) => post(`/admin/knowledge/conflicts/${cid}/ignore`), { success: 'Conflicto aceptado', ...inv })
  const d = doc.data
  const info = d?.extraction_info
  return (
    <Modal title={d?.title ?? 'Documento'} open onClose={onClose} wide>
      {!d ? <Spinner /> : (
        <div className="space-y-5">
          <div className="flex flex-wrap gap-2 text-sm">
            <Badge color={STATUS[d.status].color}>{STATUS[d.status].label}</Badge>
            {info?.pages ? <Badge>{info.pages} páginas</Badge> : null}
            {info?.ocr_pages?.length ? <Badge color="blue">OCR ({info.ocr_engine}) en págs. {info.ocr_pages.join(', ')}{info.ocr_confidence != null ? ` · confianza ${info.ocr_confidence}%` : ''}</Badge> : null}
          </div>
          {d.error && <ErrorBox error={d.error} />}
          {info?.warnings?.map((w) => <p key={w} className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">⚠️ {w}</p>)}
          {d.conflicts.length > 0 && (
            <section>
              <h3 className="mb-2 text-sm font-semibold">Diferencias con el catálogo</h3>
              <ul className="space-y-2">
                {d.conflicts.map((c) => (
                  <li key={c.id} className="rounded-lg border p-3 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span><Badge color={c.status === 'open' ? 'red' : c.status === 'ignored' ? 'yellow' : 'green'}>{c.status === 'open' ? 'Abierto' : c.status === 'ignored' ? 'Aceptado' : 'Resuelto'}</Badge>{' '}
                        {KIND_LABEL[c.kind]}: documento <strong>{c.document_value}</strong> vs catálogo <strong>{c.catalog_value}</strong></span>
                      {c.status === 'open' && isCompanyAdmin && <Button size="sm" variant="secondary" onClick={() => ignore.mutate(c.id)}>Aceptar documento</Button>}
                    </div>
                    <p className="mt-1 text-gray-500">“{c.excerpt}”</p>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-gray-500">Para resolverlo corrige el documento (sube una nueva versión) o actualiza el precio en Servicios. “Aceptar” sirve para promociones.</p>
            </section>
          )}
          <section>
            <h3 className="mb-2 text-sm font-semibold">Fragmentos indexados ({d.chunks.length})</h3>
            <ol className="max-h-72 space-y-2 overflow-y-auto">
              {d.chunks.map((c) => (
                <li key={c.id} className={`whitespace-pre-line rounded-lg p-3 text-xs ${c.has_conflict ? 'border border-red-200 bg-red-50' : 'bg-gray-50'}`}>
                  <span className="mb-1 block text-[10px] uppercase text-gray-400">#{c.position + 1}{c.metadata.page ? ` · pág. ${String(c.metadata.page)}` : ''}{c.metadata.sheet ? ` · hoja ${String(c.metadata.sheet)}` : ''}{c.metadata.ocr ? ' · OCR' : ''}</span>
                  {c.content}
                </li>
              ))}
            </ol>
          </section>
          {isCompanyAdmin && (
            <div className="flex flex-wrap justify-end gap-2">
              <input ref={replaceInput} type="file" accept={ACCEPT} className="hidden" aria-label="Nueva versión"
                onChange={(e) => e.target.files?.[0] && replace.mutate(e.target.files[0])} />
              <Button variant="secondary" onClick={() => replaceInput.current?.click()}>Subir nueva versión</Button>
              <Button variant="secondary" onClick={() => reprocess.mutate(undefined)}>Reprocesar</Button>
              <Button variant="danger" onClick={() => window.confirm('¿Eliminar el documento?') && remove.mutate(undefined)}>Eliminar</Button>
            </div>
          )}
        </div>
      )}
    </Modal>
  )
}

function Conflicts() {
  const { isCompanyAdmin } = useAuth()
  const list = useQuery({ queryKey: ['conflicts', 'open'], queryFn: () => get<Conflict[]>('/admin/knowledge/conflicts') })
  const ignore = useAction((cid: string) => post(`/admin/knowledge/conflicts/${cid}/ignore`), { success: 'Conflicto aceptado', invalidate: [['conflicts'], ['knowledge']] })
  return (
    <Card>
      {list.isLoading ? <Spinner /> : list.data?.length === 0 ? <Empty>Sin conflictos: los documentos coinciden con el catálogo ✅</Empty> : (
        <ul className="divide-y">
          {list.data?.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm">
              <div>
                <p>{KIND_LABEL[c.kind]}: documento <strong>{c.document_value}</strong> · catálogo <strong>{c.catalog_value}</strong></p>
                <p className="text-gray-500">“{c.excerpt}”</p>
              </div>
              {isCompanyAdmin && <Button size="sm" variant="secondary" onClick={() => ignore.mutate(c.id)}>Aceptar documento</Button>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function SearchTester() {
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const res = useQuery({ queryKey: ['knowledge', 'search', query], queryFn: () => get<SearchResult[]>('/admin/knowledge/search', { q: query }), enabled: !!query })
  return (
    <Card title="¿Qué encontraría la asistente?">
      <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); setQuery(q) }}>
        <div className="flex-1"><Input label="Pregunta de una clienta" value={q} onChange={(e) => setQ(e.target.value)} placeholder="ej. ¿puedo hacerme un masaje si estoy embarazada?" /></div>
        <Button type="submit" disabled={!q.trim()}>Buscar</Button>
      </form>
      <div className="mt-4 space-y-2">
        {res.isFetching && <Spinner />}
        {res.data?.length === 0 && <Empty>Sin resultados.</Empty>}
        {res.data?.map((r) => (
          <div key={r.chunk_id} className="rounded-lg border p-3 text-sm">
            <div className="mb-1 flex justify-between text-xs text-gray-500">
              <span>{r.source === 'catalog' ? <Badge color="pink">Catálogo (base de datos)</Badge> : <Badge>{r.title}</Badge>}</span>
              <span>similitud {r.similarity}</span>
            </div>
            <p className="whitespace-pre-line">{r.content}</p>
          </div>
        ))}
      </div>
    </Card>
  )
}
