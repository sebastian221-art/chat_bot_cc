// 📄 ARCHIVO: panel/components/EntityPhotoGallery.tsx
'use client'
import { useEffect, useRef, useState } from 'react'
import { getEntityPhotos, addEntityPhoto, deleteEntityPhoto, captionEntityPhoto, uploadImage, EntityPhoto } from '@/lib/api'
import { Upload, X, Loader2, ImageOff } from 'lucide-react'

// Etiquetas disponibles por tipo — debe coincidir con ENTITY_LABELS del backend
const LABELS_BY_TYPE: Record<string, { value: string; label: string }[]> = {
  event: [
    { value: 'afiche', label: '🖼️ Afiche' },
    { value: 'otra', label: '📷 Otra' },
  ],
  raffle: [
    { value: 'afiche', label: '🖼️ Afiche' },
    { value: 'premio', label: '🏆 Foto del premio' },
    { value: 'otra', label: '📷 Otra' },
  ],
  knowledge: [
    { value: 'principal', label: '🖼️ Principal' },
    { value: 'otra', label: '📷 Otra' },
  ],
  zone: [
    { value: 'principal', label: '🖼️ Principal' },
    { value: 'otra', label: '📷 Otra' },
  ],
  marketing: [
    { value: 'afiche', label: '🖼️ Afiche' },
    { value: 'otra', label: '📷 Otra' },
  ],
  cine_funcion: [
    { value: 'poster', label: '🎬 Póster' },
    { value: 'otra', label: '📷 Otra' },
  ],
}

interface Props {
  entityType: 'event' | 'raffle' | 'knowledge' | 'zone' | 'marketing' | 'cine_funcion'
  entityId: number | null
  accent?: string
}

export default function EntityPhotoGallery({ entityType, entityId, accent = 'indigo' }: Props) {
  const [photos, setPhotos] = useState<(EntityPhoto & { id: number })[]>([])
  const [loading, setLoading] = useState(false)
  const [uploading, setUploading] = useState(false)
  const labels = LABELS_BY_TYPE[entityType] || LABELS_BY_TYPE.knowledge
  const [newLabel, setNewLabel] = useState(labels[0].value)
  // De qué es la foto («Cajero Bancolombia»): Any manda la foto que corresponde a lo que preguntan
  const [newCaption, setNewCaption] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  const load = async () => {
    if (!entityId) return
    setLoading(true)
    try {
      const data = await getEntityPhotos(entityType, entityId)
      setPhotos(data)
    } catch {
      setPhotos([])
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [entityType, entityId])

  if (!entityId) {
    return (
      <div>
        <label className="text-zinc-400 text-xs font-semibold block mb-1.5">Fotos</label>
        <p className="text-zinc-600 text-xs bg-zinc-800/50 border border-dashed border-zinc-700 rounded-xl px-3 py-4 text-center">
          Guarda primero — después podrás agregarle fotos aquí mismo
        </p>
      </div>
    )
  }

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    if (!file.type.startsWith('image/') && file.type !== 'application/pdf' && !file.name.toLowerCase().endsWith('.pdf')) { alert('Solo se permiten imágenes o PDF'); return }
    if (file.size > 25 * 1024 * 1024) { alert('Máximo 25 MB por archivo'); return }

    setUploading(true)
    try {
      const url = await uploadImage(file)
      await addEntityPhoto(entityType, entityId, { photo_url: url, label: newLabel, caption: newCaption.trim() })
      setNewCaption('')
      await load()
    } catch (err: any) {
      alert('Error al subir: ' + err.message)
    } finally {
      setUploading(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleCaption = async (photoId: number, caption: string, anterior: string) => {
    if (caption.trim() === (anterior || '').trim()) return
    try {
      await captionEntityPhoto(entityType, entityId, photoId, caption.trim())
      await load()
    } catch (err: any) {
      alert('Error al guardar el nombre: ' + err.message)
    }
  }

  const handleDelete = async (photoId: number) => {
    if (!confirm('¿Eliminar esta foto?')) return
    try {
      await deleteEntityPhoto(entityType, entityId, photoId)
      await load()
    } catch (err: any) {
      alert('Error al eliminar: ' + err.message)
    }
  }

  return (
    <div>
      <label className="text-zinc-400 text-xs font-semibold block mb-1.5">
        Fotos <span className="text-zinc-600 font-normal">(puedes subir varias, cada una con su nombre)</span>
      </label>
      <p className="text-zinc-600 text-[11px] mb-2">
        Ponle nombre a cada foto (ej. «Cajero Bancolombia»): si el cliente pregunta por uno, Any manda solo esa foto;
        si pregunta en general, las manda todas.
      </p>

      {loading ? (
        <p className="text-zinc-600 text-xs py-3">Cargando fotos...</p>
      ) : photos.length === 0 ? (
        <div className="flex items-center gap-2 text-zinc-600 text-xs bg-zinc-800/50 rounded-xl px-3 py-4 mb-3">
          <ImageOff size={14} /> Sin fotos todavía
        </div>
      ) : (
        <div className="grid grid-cols-3 gap-2 mb-3">
          {photos.map(p => (
            <div key={p.id} className="flex flex-col gap-1">
            <div className="relative group">
              <img
                src={p.photo_url}
                alt={p.label}
                className="w-full h-20 object-cover rounded-lg border border-zinc-700"
                onError={e => { (e.target as HTMLImageElement).style.opacity = '0.2' }}
              />
              <span className="absolute bottom-1 left-1 text-[9px] bg-black/70 text-white px-1.5 py-0.5 rounded backdrop-blur-sm">
                {labels.find(l => l.value === p.label)?.label || p.label}
              </span>
              <button
                type="button"
                onClick={() => handleDelete(p.id)}
                className="absolute top-1 right-1 bg-black/70 text-zinc-300 hover:text-rose-400 rounded-full p-1 opacity-0 group-hover:opacity-100 transition-opacity"
              >
                <X size={11} />
              </button>
            </div>
            <input
              defaultValue={p.caption || ''}
              placeholder="Nombre de la foto"
              maxLength={120}
              onBlur={e => handleCaption(p.id, e.target.value, p.caption || '')}
              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); (e.target as HTMLInputElement).blur() } }}
              className="bg-zinc-800 border border-zinc-700 rounded-lg px-2 py-1 text-white text-[11px] focus:outline-none focus:border-indigo-500"
            />
            </div>
          ))}
        </div>
      )}

      <input
        value={newCaption}
        onChange={e => setNewCaption(e.target.value)}
        placeholder="Nombre de la foto que vas a subir (ej. Cajero Bancolombia)"
        maxLength={120}
        className="w-full mb-2 bg-zinc-800 border border-zinc-700 rounded-xl px-3 py-2 text-white text-xs focus:outline-none focus:border-indigo-500"
      />
      <div className="flex gap-2">
        <select
          value={newLabel}
          onChange={e => setNewLabel(e.target.value)}
          className="bg-zinc-800 border border-zinc-700 rounded-xl px-2 py-2 text-white text-xs focus:outline-none focus:border-indigo-500"
        >
          {labels.map(l => <option key={l.value} value={l.value}>{l.label}</option>)}
        </select>
        <input ref={fileInputRef} type="file" accept="image/*,.pdf,application/pdf" onChange={handleFile} className="hidden" />
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          disabled={uploading}
          className="flex-1 flex items-center justify-center gap-1.5 text-xs text-zinc-400 hover:text-white bg-zinc-800 hover:bg-zinc-700 rounded-xl px-3 py-2 transition-all disabled:opacity-50"
        >
          {uploading ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />}
          {uploading ? 'Subiendo...' : 'Agregar foto'}
        </button>
      </div>
    </div>
  )
}