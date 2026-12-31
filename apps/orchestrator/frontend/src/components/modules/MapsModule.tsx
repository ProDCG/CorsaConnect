import React, { useState, useEffect, useCallback } from 'react'
import {
    Map,
    Flag,
    Zap,
    Search,
    RefreshCw,
    CheckCircle2,
    AlertTriangle,
    X,
} from 'lucide-react'
import { MapCategories } from '../../types'

interface TrackLayout {
    id: string
    name: string
    has_ai_spline?: boolean
}

interface CatalogTrack {
    id: string
    name: string
    layouts?: TrackLayout[]
    has_ai_spline?: boolean
    ai_spline_valid?: boolean
    ai_spline_mismatch?: string | null
}

type CategoryKey = 'racing' | 'nohesi'
type FilterMode = 'all' | 'unassigned' | 'ai_ready' | 'racing' | 'nohesi'

const formatTrackLabel = (track: CatalogTrack | undefined, id: string): string => {
    if (track?.name) return track.name
    return id.replace(/^(ks_|ac_)/i, '').replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())
}

const getAiBadge = (track: CatalogTrack | undefined) => {
    if (!track) {
        return { label: 'Missing', cls: 'bg-red-500/15 text-red-300 border-red-500/35', ok: false }
    }
    if (track.ai_spline_mismatch) {
        return { label: 'Spline Mismatch', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/35', ok: false }
    }
    const valid = Boolean(track.ai_spline_valid ?? track.has_ai_spline)
    if (valid) {
        return { label: 'AI Ready', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35', ok: true }
    }
    return { label: 'No AI File', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/35', ok: false }
}

export const MapsModule: React.FC = () => {
    const [tracks, setTracks] = useState<CatalogTrack[]>([])
    const [categories, setCategories] = useState<MapCategories>({ racing: [], nohesi: [] })
    const [isLoading, setIsLoading] = useState<boolean>(true)
    const [searchQuery, setSearchQuery] = useState<string>('')
    const [filterMode, setFilterMode] = useState<FilterMode>('all')
    const [draggedTrackId, setDraggedTrackId] = useState<string | null>(null)
    const [dragOverZone, setDragOverZone] = useState<CategoryKey | null>(null)
    const [statusMsg, setStatusMsg] = useState<string | null>(null)

    const fetchData = useCallback(async () => {
        setIsLoading(true)
        try {
            const [catRes, mapCatRes] = await Promise.all([
                fetch('/api/catalogs'),
                fetch('/api/map_categories'),
            ])
            if (catRes.ok) {
                const catData = await catRes.json()
                if (Array.isArray(catData.tracks)) {
                    setTracks(catData.tracks)
                }
            }
            if (mapCatRes.ok) {
                const mc = await mapCatRes.json()
                setCategories({
                    racing: Array.isArray(mc.racing) ? mc.racing : [],
                    nohesi: Array.isArray(mc.nohesi) ? mc.nohesi : [],
                })
            }
        } catch (e) {
            console.error('Failed to load maps:', e)
        } finally {
            setIsLoading(false)
        }
    }, [])

    useEffect(() => {
        fetchData()
    }, [fetchData])

    const saveCategories = async (next: MapCategories, message?: string) => {
        setCategories(next)
        try {
            await fetch('/api/map_categories', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(next),
            })
            if (message) {
                setStatusMsg(message)
                setTimeout(() => setStatusMsg(null), 2500)
            }
        } catch (e) {
            console.error('Failed to save map categories:', e)
        }
    }

    const addTrackToCategory = (category: CategoryKey, trackId: string) => {
        if (categories[category].includes(trackId)) return
        const next: MapCategories = {
            ...categories,
            [category]: [...categories[category], trackId],
        }
        const t = tracks.find(x => x.id === trackId)
        const sectionName = category === 'nohesi' ? 'No Hesi' : 'Racing'
        saveCategories(next, `Added ${formatTrackLabel(t, trackId)} to ${sectionName}`)
    }

    const removeTrackFromCategory = (category: CategoryKey, trackId: string) => {
        const next: MapCategories = {
            ...categories,
            [category]: categories[category].filter(id => id !== trackId),
        }
        saveCategories(next)
    }

    const toggleTrackInCategory = (category: CategoryKey, trackId: string) => {
        if (categories[category].includes(trackId)) {
            removeTrackFromCategory(category, trackId)
        } else {
            addTrackToCategory(category, trackId)
        }
    }

    const handleDropOnZone = (category: CategoryKey) => {
        if (draggedTrackId) {
            addTrackToCategory(category, draggedTrackId)
        }
        setDraggedTrackId(null)
        setDragOverZone(null)
    }

    const trackById = new globalThis.Map<string, CatalogTrack>()
    for (const t of tracks) trackById.set(t.id, t)

    const filteredTracks = tracks.filter(t => {
        const q = searchQuery.trim().toLowerCase()
        if (q && !t.name.toLowerCase().includes(q) && !t.id.toLowerCase().includes(q)) {
            return false
        }
        const inRacing = categories.racing.includes(t.id)
        const inNoHesi = categories.nohesi.includes(t.id)
        const aiOk = Boolean((t.ai_spline_valid ?? t.has_ai_spline) && !t.ai_spline_mismatch)
        if (filterMode === 'unassigned') return !inRacing && !inNoHesi
        if (filterMode === 'ai_ready') return aiOk
        if (filterMode === 'racing') return inRacing
        if (filterMode === 'nohesi') return inNoHesi
        return true
    })

    const renderDropZone = (category: CategoryKey) => {
        const isNoHesi = category === 'nohesi'
        const list = categories[category]
        const isOver = dragOverZone === category
        return (
            <div
                onDragOver={e => {
                    e.preventDefault()
                    e.dataTransfer.dropEffect = 'copy'
                    if (dragOverZone !== category) setDragOverZone(category)
                }}
                onDragLeave={() => {
                    if (dragOverZone === category) setDragOverZone(null)
                }}
                onDrop={e => {
                    e.preventDefault()
                    handleDropOnZone(category)
                }}
                className={`rounded-2xl border p-4 flex flex-col min-h-[200px] transition-all ${
                    isOver
                        ? isNoHesi
                            ? 'bg-purple-500/15 border-purple-400 ring-2 ring-purple-400/30'
                            : 'bg-blue-500/15 border-blue-400 ring-2 ring-blue-400/30'
                        : isNoHesi
                        ? 'bg-purple-500/[0.04] border-purple-500/25'
                        : 'bg-blue-500/[0.04] border-blue-500/25'
                }`}
            >
                <div className="flex items-center justify-between gap-2 mb-3">
                    <div className="flex items-center gap-2">
                        {isNoHesi ? (
                            <Zap size={16} className="text-purple-400" />
                        ) : (
                            <Flag size={16} className="text-blue-400" />
                        )}
                        <h3 className="text-xs font-black uppercase tracking-wider text-white">
                            {isNoHesi ? 'No Hesi Maps' : 'Racing Maps'}
                        </h3>
                    </div>
                    <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-black ${
                            isNoHesi
                                ? 'bg-purple-500/20 text-purple-300 border border-purple-500/30'
                                : 'bg-blue-500/20 text-blue-300 border border-blue-500/30'
                        }`}
                    >
                        {list.length}
                    </span>
                </div>

                {list.length === 0 ? (
                    <div className="flex-1 flex flex-col items-center justify-center rounded-xl border border-dashed border-white/10 py-8 px-4 text-center">
                        <Map size={22} className="text-white/20 mb-2" />
                        <p className="text-[11px] font-bold text-white/40">
                            Drag maps here or click {isNoHesi ? 'No Hesi' : 'Racing'} below
                        </p>
                    </div>
                ) : (
                    <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
                        {list.map(id => {
                            const track = trackById.get(id)
                            const badge = getAiBadge(track)
                            return (
                                <div
                                    key={id}
                                    className="flex items-center gap-2.5 px-2.5 py-2 rounded-xl bg-black/40 border border-white/10 hover:border-white/20 transition-all"
                                >
                                    <div className="w-10 h-8 rounded-lg bg-black/60 border border-white/5 overflow-hidden flex items-center justify-center shrink-0">
                                        <img
                                            src={`/api/tracks/${encodeURIComponent(id)}/map`}
                                            alt={id}
                                            className="w-full h-full object-contain p-0.5 opacity-90"
                                            onError={e => {
                                                ;(e.currentTarget as HTMLImageElement).style.display = 'none'
                                            }}
                                        />
                                    </div>
                                    <div className="flex-1 min-w-0">
                                        <div className="text-xs font-bold text-white truncate">
                                            {formatTrackLabel(track, id)}
                                        </div>
                                        <div className="flex items-center gap-1.5 mt-0.5">
                                            <span className={`px-1.5 py-0.2 rounded border text-[9px] font-black uppercase tracking-wider ${badge.cls}`}>
                                                {isNoHesi && badge.ok ? 'Traffic Ready' : badge.label}
                                            </span>
                                            {isNoHesi && !badge.ok && (
                                                <AlertTriangle size={10} className="text-amber-400 shrink-0" />
                                            )}
                                        </div>
                                    </div>
                                    <button
                                        type="button"
                                        onClick={() => removeTrackFromCategory(category, id)}
                                        className="p-1 text-white/30 hover:text-red-400 rounded transition-colors shrink-0"
                                        title={`Remove from ${isNoHesi ? 'No Hesi' : 'Racing'}`}
                                    >
                                        <X size={13} />
                                    </button>
                                </div>
                            )
                        })}
                    </div>
                )}
            </div>
        )
    }

    return (
        <div className="space-y-6">
            {/* Header */}
            <div className="bg-ridge-panel border border-white/10 rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-3">
                    <div className="p-3 bg-indigo-500/10 border border-indigo-500/20 rounded-xl text-indigo-400">
                        <Map size={22} />
                    </div>
                    <div>
                        <h2 className="text-base font-black text-white uppercase tracking-wider">
                            Maps
                        </h2>
                        <p className="text-xs text-white/50">
                            Assign tracks to Racing or No Hesi by dragging or clicking.
                        </p>
                    </div>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                    <div className="flex items-center gap-2 text-xs">
                        <span className="px-2.5 py-1 rounded-lg bg-blue-500/15 border border-blue-500/30 text-blue-300 font-black uppercase tracking-wider text-[10px]">
                            Racing: {categories.racing.length}
                        </span>
                        <span className="px-2.5 py-1 rounded-lg bg-purple-500/15 border border-purple-500/30 text-purple-300 font-black uppercase tracking-wider text-[10px]">
                            No Hesi: {categories.nohesi.length}
                        </span>
                        <span className="px-2.5 py-1 rounded-lg bg-white/5 border border-white/10 text-white/60 font-bold text-[10px] uppercase tracking-wider">
                            {tracks.length} Installed
                        </span>
                    </div>
                    <button
                        type="button"
                        onClick={fetchData}
                        className="px-3 py-1.5 bg-white/5 hover:bg-white/10 border border-white/10 rounded-xl text-xs font-bold text-white/80 flex items-center gap-1.5 transition-all"
                    >
                        <RefreshCw size={13} className={isLoading ? 'animate-spin' : ''} />
                        Refresh
                    </button>
                </div>
            </div>

            {statusMsg && (
                <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl text-xs text-emerald-300 flex items-center gap-2">
                    <CheckCircle2 size={15} className="text-emerald-400" />
                    <span>{statusMsg}</span>
                </div>
            )}

            {/* Two Category Drop Zones */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                {renderDropZone('racing')}
                {renderDropZone('nohesi')}
            </div>

            {/* Master Track Catalog */}
            <div className="bg-ridge-panel border border-white/10 rounded-2xl p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="relative w-full sm:w-80">
                        <Search size={15} className="absolute left-3 top-2.5 text-white/40 pointer-events-none" />
                        <input
                            type="text"
                            value={searchQuery}
                            onChange={e => setSearchQuery(e.target.value)}
                            placeholder="Search installed tracks..."
                            className="w-full bg-[#181818] border border-white/15 rounded-xl pl-9 pr-3 py-2 text-xs text-white placeholder-white/40 focus:outline-none focus:border-ridge-brand"
                        />
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                        {(
                            [
                                { id: 'all', label: 'All' },
                                { id: 'unassigned', label: 'Unassigned' },
                                { id: 'ai_ready', label: 'AI Ready' },
                                { id: 'racing', label: 'Racing' },
                                { id: 'nohesi', label: 'No Hesi' },
                            ] as { id: FilterMode; label: string }[]
                        ).map(opt => (
                            <button
                                key={opt.id}
                                type="button"
                                onClick={() => setFilterMode(opt.id)}
                                className={`px-3 py-1.5 rounded-lg text-[10px] font-black uppercase tracking-wider border transition-all ${
                                    filterMode === opt.id
                                        ? 'bg-ridge-brand text-white border-ridge-brand'
                                        : 'bg-white/5 text-white/55 border-white/10 hover:text-white'
                                }`}
                            >
                                {opt.label}
                            </button>
                        ))}
                    </div>
                </div>

                {isLoading ? (
                    <div className="py-12 text-center text-white/40 text-xs">
                        <RefreshCw size={22} className="animate-spin mx-auto mb-2 text-indigo-400" />
                        Loading tracks...
                    </div>
                ) : filteredTracks.length === 0 ? (
                    <div className="py-12 text-center text-white/35 text-xs">
                        No tracks match your search.
                    </div>
                ) : (
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3.5">
                        {filteredTracks.map(track => {
                            const inRacing = categories.racing.includes(track.id)
                            const inNoHesi = categories.nohesi.includes(track.id)
                            const badge = getAiBadge(track)
                            const layoutCount = track.layouts?.length || 0
                            return (
                                <div
                                    key={track.id}
                                    draggable
                                    onDragStart={e => {
                                        setDraggedTrackId(track.id)
                                        e.dataTransfer.effectAllowed = 'copy'
                                    }}
                                    onDragEnd={() => {
                                        setDraggedTrackId(null)
                                        setDragOverZone(null)
                                    }}
                                    className="rounded-xl bg-[#141417] border border-white/10 hover:border-white/25 p-3 flex flex-col gap-2.5 cursor-grab active:cursor-grabbing transition-all"
                                >
                                    <div className="flex items-start gap-2.5">
                                        <div className="w-14 h-11 rounded-lg bg-black/60 border border-white/5 overflow-hidden flex items-center justify-center shrink-0 relative">
                                            <Map size={16} className="text-white/15 absolute" />
                                            <img
                                                src={`/api/tracks/${encodeURIComponent(track.id)}/map`}
                                                alt={track.name}
                                                className="w-full h-full object-contain p-1 relative z-10 opacity-90"
                                                onError={e => {
                                                    ;(e.currentTarget as HTMLImageElement).style.display = 'none'
                                                }}
                                            />
                                        </div>
                                        <div className="flex-1 min-w-0">
                                            <div className="text-xs font-black text-white truncate" title={track.name}>
                                                {track.name}
                                            </div>
                                            <div className="flex flex-wrap items-center gap-1 mt-1">
                                                <span className={`px-1.5 py-0.2 rounded border text-[8px] font-black uppercase tracking-wider ${badge.cls}`}>
                                                    {badge.label}
                                                </span>
                                                {layoutCount > 1 && (
                                                    <span className="px-1.5 py-0.2 rounded bg-white/5 border border-white/10 text-[8px] font-bold text-white/45 uppercase">
                                                        {layoutCount} Layouts
                                                    </span>
                                                )}
                                            </div>
                                        </div>
                                    </div>

                                    <div className="flex items-center gap-1.5 pt-2 border-t border-white/5">
                                        <button
                                            type="button"
                                            onClick={() => toggleTrackInCategory('racing', track.id)}
                                            className={`flex-1 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-wider border flex items-center justify-center gap-1 transition-all ${
                                                inRacing
                                                    ? 'bg-blue-500/25 border-blue-400/60 text-blue-200'
                                                    : 'bg-white/5 border-white/10 text-white/45 hover:text-blue-200 hover:border-blue-500/40'
                                            }`}
                                        >
                                            <Flag size={10} />
                                            Racing
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() => toggleTrackInCategory('nohesi', track.id)}
                                            className={`flex-1 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-wider border flex items-center justify-center gap-1 transition-all ${
                                                inNoHesi
                                                    ? 'bg-purple-500/25 border-purple-400/60 text-purple-200'
                                                    : 'bg-white/5 border-white/10 text-white/45 hover:text-purple-200 hover:border-purple-500/40'
                                            }`}
                                        >
                                            <Zap size={10} />
                                            No Hesi
                                        </button>
                                    </div>
                                </div>
                            )
                        })}
                    </div>
                )}
            </div>
        </div>
    )
}
