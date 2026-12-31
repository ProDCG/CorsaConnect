import React, { useState, useEffect, useCallback } from 'react'
import {
    Map,
    Flag,
    Zap,
    Search,
    RefreshCw,
    Check,
    CheckCircle2,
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
type FilterMode = 'all' | 'racing' | 'nohesi' | 'both' | 'unassigned' | 'ai_ready'

const formatTrackLabel = (track: CatalogTrack | undefined, id: string): string => {
    if (track?.name) return track.name
    return id.replace(/^(ks_|ac_)/i, '').replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())
}

const getAiBadge = (track: CatalogTrack) => {
    if (track.ai_spline_mismatch) {
        return { label: 'Spline Mismatch', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/35' }
    }
    const valid = Boolean(track.ai_spline_valid ?? track.has_ai_spline)
    if (valid) {
        return { label: 'AI Ready', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' }
    }
    return { label: 'No AI File', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/35' }
}

export const MapsModule: React.FC = () => {
    const [tracks, setTracks] = useState<CatalogTrack[]>([])
    const [categories, setCategories] = useState<MapCategories>({ racing: [], nohesi: [] })
    const [isLoading, setIsLoading] = useState<boolean>(true)
    const [searchQuery, setSearchQuery] = useState<string>('')
    const [filterMode, setFilterMode] = useState<FilterMode>('all')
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
                setTimeout(() => setStatusMsg(null), 2200)
            }
        } catch (e) {
            console.error('Failed to save map categories:', e)
        }
    }

    const toggleTrackInCategory = (category: CategoryKey, trackId: string) => {
        const exists = categories[category].includes(trackId)
        const nextList = exists
            ? categories[category].filter(id => id !== trackId)
            : [...categories[category], trackId]
        const next: MapCategories = { ...categories, [category]: nextList }
        const track = tracks.find(x => x.id === trackId)
        const sectionName = category === 'nohesi' ? 'No Hesi' : 'Racing'
        saveCategories(
            next,
            exists
                ? `Removed ${formatTrackLabel(track, trackId)} from ${sectionName}`
                : `Added ${formatTrackLabel(track, trackId)} to ${sectionName}`
        )
    }

    const bothCount = categories.racing.filter(id => categories.nohesi.includes(id)).length

    const filteredTracks = tracks.filter(t => {
        const q = searchQuery.trim().toLowerCase()
        if (q && !t.name.toLowerCase().includes(q) && !t.id.toLowerCase().includes(q)) {
            return false
        }
        const inRacing = categories.racing.includes(t.id)
        const inNoHesi = categories.nohesi.includes(t.id)
        const aiOk = Boolean((t.ai_spline_valid ?? t.has_ai_spline) && !t.ai_spline_mismatch)
        if (filterMode === 'racing') return inRacing
        if (filterMode === 'nohesi') return inNoHesi
        if (filterMode === 'both') return inRacing && inNoHesi
        if (filterMode === 'unassigned') return !inRacing && !inNoHesi
        if (filterMode === 'ai_ready') return aiOk
        return true
    })

    const filterOptions: { id: FilterMode; label: string; count: number }[] = [
        { id: 'all', label: 'All', count: tracks.length },
        { id: 'racing', label: 'Racing', count: categories.racing.length },
        { id: 'nohesi', label: 'No Hesi', count: categories.nohesi.length },
        { id: 'both', label: 'Both', count: bothCount },
        {
            id: 'unassigned',
            label: 'Unassigned',
            count: tracks.filter(t => !categories.racing.includes(t.id) && !categories.nohesi.includes(t.id)).length,
        },
        {
            id: 'ai_ready',
            label: 'AI Ready',
            count: tracks.filter(t => Boolean((t.ai_spline_valid ?? t.has_ai_spline) && !t.ai_spline_mismatch)).length,
        },
    ]

    return (
        <div className="space-y-5">
            {/* Compact Header Toolbar */}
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
                            Toggle Racing and/or No Hesi on each track — maps can belong to both.
                        </p>
                    </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    <span className="px-2.5 py-1 rounded-lg bg-blue-500/15 border border-blue-500/30 text-blue-300 font-black uppercase tracking-wider text-[10px]">
                        Racing: {categories.racing.length}
                    </span>
                    <span className="px-2.5 py-1 rounded-lg bg-purple-500/15 border border-purple-500/30 text-purple-300 font-black uppercase tracking-wider text-[10px]">
                        No Hesi: {categories.nohesi.length}
                    </span>
                    <span className="px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 font-black uppercase tracking-wider text-[10px]">
                        Both: {bothCount}
                    </span>
                    <span className="px-2.5 py-1 rounded-lg bg-white/5 border border-white/10 text-white/60 font-bold text-[10px] uppercase tracking-wider">
                        {tracks.length} Installed
                    </span>
                    <button
                        type="button"
                        onClick={fetchData}
                        className="ml-1 px-3 py-1.5 bg-white/5 hover:bg-white/10 border border-white/10 rounded-xl text-xs font-bold text-white/80 flex items-center gap-1.5 transition-all"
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

            {/* Search & Filter Toolbar */}
            <div className="bg-ridge-panel border border-white/10 rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="relative w-full sm:w-80">
                    <Search size={15} className="absolute left-3 top-2.5 text-white/40 pointer-events-none" />
                    <input
                        type="text"
                        value={searchQuery}
                        onChange={e => setSearchQuery(e.target.value)}
                        placeholder="Search tracks by name or ID..."
                        className="w-full bg-[#181818] border border-white/15 rounded-xl pl-9 pr-3 py-2 text-xs text-white placeholder-white/40 focus:outline-none focus:border-ridge-brand"
                    />
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                    {filterOptions.map(opt => (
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
                            {opt.label} ({opt.count})
                        </button>
                    ))}
                </div>
            </div>

            {/* Full-Width Tabulated Track Grid */}
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
                {isLoading ? (
                    <div className="col-span-full py-16 text-center text-white/40 text-xs">
                        <RefreshCw size={24} className="animate-spin mx-auto mb-2 text-indigo-400" />
                        Loading tracks...
                    </div>
                ) : filteredTracks.length === 0 ? (
                    <div className="col-span-full py-16 text-center text-white/40 text-xs">
                        No tracks match your search or filter.
                    </div>
                ) : (
                    filteredTracks.map(track => {
                        const inRacing = categories.racing.includes(track.id)
                        const inNoHesi = categories.nohesi.includes(track.id)
                        const inBoth = inRacing && inNoHesi
                        const badge = getAiBadge(track)
                        const layoutCount = track.layouts?.length || 0

                        const cardClass = inBoth
                            ? 'bg-gradient-to-br from-blue-500/[0.09] to-purple-500/[0.11] border-emerald-400/45 shadow-lg shadow-emerald-500/5'
                            : inRacing
                            ? 'bg-blue-500/[0.06] border-blue-400/40'
                            : inNoHesi
                            ? 'bg-purple-500/[0.07] border-purple-400/40'
                            : 'bg-[#141417] border-white/10 hover:border-white/25'

                        return (
                            <div
                                key={track.id}
                                className={`rounded-2xl border p-4 flex flex-col justify-between gap-3 transition-all ${cardClass}`}
                            >
                                <div className="space-y-2.5">
                                    <div className="flex items-start justify-between gap-2">
                                        <div className="w-14 h-12 rounded-xl bg-black/50 border border-white/10 overflow-hidden flex items-center justify-center shrink-0 relative">
                                            <Map size={18} className="text-white/15 absolute" />
                                            <img
                                                src={`/api/tracks/${encodeURIComponent(track.id)}/map`}
                                                alt={track.name}
                                                className="w-full h-full object-contain p-1 relative z-10 opacity-90"
                                                onError={e => {
                                                    ;(e.currentTarget as HTMLImageElement).style.display = 'none'
                                                }}
                                            />
                                        </div>

                                        {inBoth && (
                                            <span className="px-2 py-0.5 rounded-md bg-emerald-500/20 border border-emerald-400/40 text-emerald-300 text-[9px] font-black uppercase tracking-wider shrink-0">
                                                Both
                                            </span>
                                        )}
                                    </div>

                                    <div className="min-w-0">
                                        <h4 className="font-black italic uppercase text-xs tracking-tight text-white truncate" title={track.name}>
                                            {track.name}
                                        </h4>
                                        <code className="text-[9px] font-mono text-white/35 truncate block mt-0.5">
                                            {track.id}
                                        </code>
                                        <div className="flex flex-wrap items-center gap-1 mt-1.5">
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

                                <div className="flex items-center gap-2 pt-2 border-t border-white/10">
                                    <button
                                        type="button"
                                        onClick={() => toggleTrackInCategory('racing', track.id)}
                                        className={`flex-1 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-wider border flex items-center justify-center gap-1 transition-all ${
                                            inRacing
                                                ? 'bg-blue-500/25 border-blue-400/60 text-blue-100'
                                                : 'bg-white/5 border-white/10 text-white/45 hover:text-blue-200 hover:border-blue-500/40'
                                        }`}
                                    >
                                        {inRacing ? <Check size={10} /> : <Flag size={10} />}
                                        Racing
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => toggleTrackInCategory('nohesi', track.id)}
                                        className={`flex-1 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-wider border flex items-center justify-center gap-1 transition-all ${
                                            inNoHesi
                                                ? 'bg-purple-500/25 border-purple-400/60 text-purple-100'
                                                : 'bg-white/5 border-white/10 text-white/45 hover:text-purple-200 hover:border-purple-500/40'
                                        }`}
                                    >
                                        {inNoHesi ? <Check size={10} /> : <Zap size={10} />}
                                        No Hesi
                                    </button>
                                </div>
                            </div>
                        )
                    })
                )}
            </div>
        </div>
    )
}
