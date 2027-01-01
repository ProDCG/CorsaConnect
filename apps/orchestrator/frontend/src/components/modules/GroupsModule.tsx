import React, { useState, useEffect } from 'react'
import {
    Zap,
    Flag,
    Sparkles,
    Plus,
    Trash2,
    CheckCircle2,
    GripVertical,
    ChevronDown,
    ChevronUp,
    X,
} from 'lucide-react'
import GroupManager from '../GroupManager'
import { useLiveStream } from '../../context/LiveStreamContext'
import { MapCategories, Preset } from '../../types'

interface CatalogTrack {
    id: string
    name: string
}

interface CarPresetOption {
    id: string
    name: string
    car_ids: string[]
}

const CUSTOM_TRAFFIC_PRESETS = [
    { id: 'light', label: 'Light', density: 4, pool: 12, maxSpeed: 90, aggression: 0.25 },
    { id: 'medium', label: 'Medium', density: 8, pool: 24, maxSpeed: 100, aggression: 0.45 },
    { id: 'heavy', label: 'Heavy', density: 14, pool: 36, maxSpeed: 110, aggression: 0.6 },
    { id: 'dense', label: 'Dense', density: 20, pool: 48, maxSpeed: 120, aggression: 0.75 },
]

export const GroupsModule: React.FC<{
    catalogCars?: any[]
    catalogTracks?: any[]
    onQuickLaunchGroup?: (preset: any) => void
    onNavigateMaps?: () => void
}> = ({ onNavigateMaps }) => {
    const { groups, rigs, refresh } = useLiveStream()
    const [carPool, setCarPool] = useState<string[]>([])
    const [mapPool, setMapPool] = useState<string[]>([])
    const [mapCategories, setMapCategories] = useState<MapCategories>({ racing: [], nohesi: [] })
    const [tracks, setTracks] = useState<CatalogTrack[]>([])
    const [carPresets, setCarPresets] = useState<CarPresetOption[]>([])
    const [savedLineups, setSavedLineups] = useState<Preset[]>([])
    const [selectedGroupId, setSelectedGroupId] = useState<string | null>(null)
    const [isMinimized, setIsMinimized] = useState<boolean>(() => {
        try {
            return localStorage.getItem('corsa_quickstarts_minimized') === 'true'
        } catch {
            return false
        }
    })
    const [draggedLineupId, setDraggedLineupId] = useState<string | null>(null)
    const [dragOverLineupId, setDragOverLineupId] = useState<string | null>(null)
    const [showAddModal, setShowAddModal] = useState<boolean>(false)
    const [modalTab, setModalTab] = useState<'session' | 'custom'>('session')
    const [statusMsg, setStatusMsg] = useState<string | null>(null)

    // Modal fields — From Session
    const [newLineupName, setNewLineupName] = useState<string>('')
    const [sourceGroupId, setSourceGroupId] = useState<string>('')

    // Modal fields — Create Custom
    const [customMode, setCustomMode] = useState<'racing' | 'nohesi'>('racing')
    const [customTrack, setCustomTrack] = useState<string>('')
    const [customCarPresetId, setCustomCarPresetId] = useState<string>('')
    const [customWeather, setCustomWeather] = useState<string>('15')
    const [customLaps, setCustomLaps] = useState<number>(10)
    const [customAiMode, setCustomAiMode] = useState<'off' | 'race'>('off')
    const [customAiCount, setCustomAiCount] = useState<number>(6)
    const [customTrafficPresetId, setCustomTrafficPresetId] = useState<string>('medium')

    const toggleMinimized = () => {
        setIsMinimized(prev => {
            const next = !prev
            try {
                localStorage.setItem('corsa_quickstarts_minimized', String(next))
            } catch {
                // Ignore storage errors
            }
            return next
        })
    }

    const fetchLineupsAndPools = () => {
        Promise.all([
            fetch('/carpool').then(r => (r.ok ? r.json() : [])).catch(() => []),
            fetch('/mappool').then(r => (r.ok ? r.json() : [])).catch(() => []),
            fetch('/presets').then(r => (r.ok ? r.json() : [])).catch(() => []),
            fetch('/api/map_categories').then(r => (r.ok ? r.json() : null)).catch(() => null),
            fetch('/api/catalogs').then(r => (r.ok ? r.json() : null)).catch(() => null),
            fetch('/api/car_presets').then(r => (r.ok ? r.json() : [])).catch(() => []),
        ]).then(([cars, maps, presetsData, mcData, catData, cpData]) => {
            if (Array.isArray(cars)) setCarPool(cars)
            if (Array.isArray(maps)) setMapPool(maps)
            if (Array.isArray(presetsData)) setSavedLineups(presetsData)
            if (mcData && typeof mcData === 'object') {
                setMapCategories({
                    racing: Array.isArray(mcData.racing) ? mcData.racing : [],
                    nohesi: Array.isArray(mcData.nohesi) ? mcData.nohesi : [],
                })
            }
            if (catData && Array.isArray(catData.tracks)) {
                setTracks(catData.tracks.map((t: any) => ({ id: t.id, name: t.name })))
            }
            if (Array.isArray(cpData)) {
                setCarPresets(
                    cpData.map((p: any) => ({
                        id: p.id,
                        name: p.name,
                        car_ids: p.car_ids || p.cars || [],
                    }))
                )
            }
        })
    }

    useEffect(() => {
        fetchLineupsAndPools()
    }, [])

    const openAddModal = (initialTab: 'session' | 'custom' = 'session') => {
        setModalTab(groups.length > 0 ? initialTab : 'custom')
        setNewLineupName('')
        setSourceGroupId(selectedGroupId || groups[0]?.id || '')
        const activeGroup = groups.find(g => g.id === selectedGroupId) || groups[0]
        const initMode = activeGroup?.mode === 'nohesi' ? 'nohesi' : 'racing'
        setCustomMode(initMode)
        const catList = initMode === 'nohesi' ? mapCategories.nohesi : mapCategories.racing
        setCustomTrack(catList[0] || activeGroup?.track || tracks[0]?.id || 'monza')
        setCustomWeather(activeGroup?.weather && activeGroup.weather !== 'None' ? activeGroup.weather : '15')
        setCustomCarPresetId('')
        setCustomLaps(activeGroup?.race_laps || 10)
        setCustomAiMode(activeGroup?.ai_mode === 'race' ? 'race' : 'off')
        setCustomAiCount(activeGroup?.ai_count || 6)
        setCustomTrafficPresetId('medium')
        setShowAddModal(true)
    }

    const persistPresets = async (updated: Preset[]) => {
        setSavedLineups(updated)
        try {
            await fetch('/presets', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(updated),
            })
        } catch (err) {
            console.error('Failed to save presets:', err)
        }
    }

    const handleSavePreset = async (e: React.FormEvent) => {
        e.preventDefault()
        if (!newLineupName.trim()) return

        let newPreset: Preset
        if (modalTab === 'session') {
            const activeGroup = groups.find(g => g.id === sourceGroupId) || groups.find(g => g.id === selectedGroupId) || groups[0]
            const modeVal = activeGroup?.mode === 'nohesi' ? 'nohesi' : 'racing'
            newPreset = {
                id: `lineup_${Date.now()}`,
                name: newLineupName.trim(),
                mode: modeVal,
                track: activeGroup?.track || 'monza',
                track_layout: activeGroup?.track_layout || null,
                weather: activeGroup?.weather && activeGroup.weather !== 'None' ? activeGroup.weather : '15',
                practice_time: activeGroup?.practice_time ?? 10,
                qualy_time: activeGroup?.qualy_time ?? 10,
                race_laps: activeGroup?.race_laps ?? 10,
                race_time: activeGroup?.session_duration_min ?? 30,
                allow_drs: true,
                car_pool: activeGroup?.car_pool && activeGroup.car_pool.length > 0 ? activeGroup.car_pool : carPool,
                ai_mode: modeVal === 'nohesi' ? 'traffic' : (activeGroup?.ai_mode === 'race' ? 'race' : 'off'),
                ai_count: activeGroup?.ai_count ?? (modeVal === 'nohesi' ? 24 : 0),
                ai_difficulty: activeGroup?.ai_difficulty ?? 80,
                traffic_density: activeGroup?.traffic_density ?? 10,
                traffic_max_speed_kph: activeGroup?.traffic_max_speed_kph ?? 110,
                traffic_aggression: activeGroup?.traffic_aggression ?? 0.5,
                traffic_two_way: activeGroup?.traffic_two_way ?? false,
                overtake_enabled: modeVal === 'nohesi' ? (activeGroup?.overtake_enabled ?? true) : false,
                freeplay: activeGroup?.freeplay ?? (modeVal === 'nohesi'),
                practice_enabled: activeGroup?.practice_enabled ?? (modeVal === 'nohesi'),
                qualy_enabled: activeGroup?.qualy_enabled ?? false,
                race_enabled: activeGroup?.race_enabled ?? (modeVal === 'racing'),
            }
        } else {
            const presetCars = customCarPresetId
                ? (carPresets.find(p => p.id === customCarPresetId)?.car_ids || [])
                : carPool
            const trafficPreset = CUSTOM_TRAFFIC_PRESETS.find(p => p.id === customTrafficPresetId) || CUSTOM_TRAFFIC_PRESETS[1]
            newPreset = {
                id: `lineup_${Date.now()}`,
                name: newLineupName.trim(),
                mode: customMode,
                track: customTrack || 'monza',
                track_layout: null,
                weather: customWeather && customWeather !== 'None' ? customWeather : '15',
                practice_time: 10,
                qualy_time: 10,
                race_laps: customMode === 'racing' ? Math.max(1, customLaps) : 10,
                race_time: 30,
                allow_drs: true,
                car_pool: presetCars,
                ai_mode: customMode === 'nohesi' ? 'traffic' : customAiMode,
                ai_count: customMode === 'nohesi' ? trafficPreset.pool : (customAiMode === 'race' ? Math.max(1, customAiCount) : 0),
                ai_difficulty: 80,
                traffic_density: customMode === 'nohesi' ? trafficPreset.density : 10,
                traffic_max_speed_kph: customMode === 'nohesi' ? trafficPreset.maxSpeed : 100,
                traffic_aggression: customMode === 'nohesi' ? trafficPreset.aggression : 0.5,
                traffic_two_way: false,
                overtake_enabled: customMode === 'nohesi',
                freeplay: customMode === 'nohesi',
                practice_enabled: customMode === 'nohesi',
                qualy_enabled: false,
                race_enabled: customMode === 'racing',
            }
        }

        await persistPresets([...savedLineups, newPreset])
        setNewLineupName('')
        setShowAddModal(false)
        setStatusMsg(`Saved preset "${newPreset.name}"`)
        setTimeout(() => setStatusMsg(null), 3000)
    }

    const handleApplySavedLineup = async (preset: Preset) => {
        const modeVal = preset.mode === 'nohesi' ? 'nohesi' : 'racing'
        const payload: Record<string, unknown> = {
            mode: modeVal,
            track: preset.track,
            weather: preset.weather,
            race_laps: preset.race_laps,
            qualy_time: preset.qualy_time,
            practice_time: preset.practice_time,
            car_pool: preset.car_pool,
            ai_mode: modeVal === 'nohesi' ? 'traffic' : (preset.ai_mode === 'race' ? 'race' : 'off'),
            overtake_enabled: modeVal === 'nohesi' ? (preset.overtake_enabled ?? true) : false,
        }
        if (preset.track_layout !== undefined && preset.track_layout !== null) {
            payload.track_layout = preset.track_layout
        }
        if (preset.ai_count !== undefined && preset.ai_count !== null) {
            payload.ai_count = preset.ai_count
        }
        if (preset.ai_difficulty !== undefined && preset.ai_difficulty !== null) {
            payload.ai_difficulty = preset.ai_difficulty
        }
        if (preset.traffic_density !== undefined && preset.traffic_density !== null) {
            payload.traffic_density = preset.traffic_density
        }
        if (preset.traffic_max_speed_kph !== undefined && preset.traffic_max_speed_kph !== null) {
            payload.traffic_max_speed_kph = preset.traffic_max_speed_kph
        }
        if (preset.traffic_aggression !== undefined && preset.traffic_aggression !== null) {
            payload.traffic_aggression = preset.traffic_aggression
        }
        if (preset.traffic_two_way !== undefined && preset.traffic_two_way !== null) {
            payload.traffic_two_way = preset.traffic_two_way
        }
        if (preset.freeplay !== undefined && preset.freeplay !== null) {
            payload.freeplay = preset.freeplay
        }
        if (preset.practice_enabled !== undefined && preset.practice_enabled !== null) {
            payload.practice_enabled = preset.practice_enabled
        }
        if (preset.qualy_enabled !== undefined && preset.qualy_enabled !== null) {
            payload.qualy_enabled = preset.qualy_enabled
        }
        if (preset.race_enabled !== undefined && preset.race_enabled !== null) {
            payload.race_enabled = preset.race_enabled
        }

        try {
            const targetId = selectedGroupId && groups.some(g => g.id === selectedGroupId)
                ? selectedGroupId
                : groups[0]?.id
            if (targetId) {
                await fetch(`/groups/${targetId}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                })
                setSelectedGroupId(targetId)
            } else {
                const res = await fetch('/groups', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        name: preset.name,
                        mode: modeVal,
                    }),
                })
                if (res.ok) {
                    const newGroup = await res.json()
                    await fetch(`/groups/${newGroup.id}`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(payload),
                    })
                    setSelectedGroupId(newGroup.id)
                }
            }
            refresh()
            setStatusMsg(`Loaded "${preset.name}"`)
            setTimeout(() => setStatusMsg(null), 3000)
        } catch (e) {
            console.error('Failed to apply saved lineup:', e)
        }
    }

    const handleDeleteSavedLineup = async (presetId: string) => {
        await persistPresets(savedLineups.filter(p => p.id !== presetId))
    }

    const handleDropSavedLineup = async (targetId: string) => {
        if (!draggedLineupId || draggedLineupId === targetId) {
            setDraggedLineupId(null)
            setDragOverLineupId(null)
            return
        }
        const fromIdx = savedLineups.findIndex(p => p.id === draggedLineupId)
        const toIdx = savedLineups.findIndex(p => p.id === targetId)
        if (fromIdx === -1 || toIdx === -1) {
            setDraggedLineupId(null)
            setDragOverLineupId(null)
            return
        }
        const updated = [...savedLineups]
        const [moved] = updated.splice(fromIdx, 1)
        updated.splice(toIdx, 0, moved)
        setDraggedLineupId(null)
        setDragOverLineupId(null)
        await persistPresets(updated)
    }

    const customModeTracks = (() => {
        const list = customMode === 'nohesi' ? mapCategories.nohesi : mapCategories.racing
        if (list.length > 0) {
            const matched = tracks.filter(t => list.includes(t.id))
            if (matched.length > 0) return matched
        }
        return tracks
    })()

    return (
        <div className="space-y-4">
            {/* Status Alert Banner */}
            {statusMsg && (
                <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl text-xs text-emerald-300 flex items-center gap-2">
                    <CheckCircle2 size={15} className="text-emerald-400" />
                    <span>{statusMsg}</span>
                </div>
            )}

            {/* Minimizable Quick Starts & Saved Lineups Section */}
            <div className="bg-ridge-panel border border-white/10 rounded-2xl overflow-hidden transition-all">
                <div className="px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2.5 min-w-0 flex-wrap">
                        <Sparkles size={16} className="text-ridge-brand shrink-0" />
                        <h3 className="text-xs font-black text-white uppercase tracking-wider shrink-0">
                            Quick Starts &amp; Saved Lineups
                        </h3>
                        <span className="px-2 py-0.5 rounded-full bg-white/5 border border-white/10 text-[10px] font-black text-white/60">
                            {savedLineups.length}
                        </span>

                        {isMinimized && savedLineups.length > 0 && (
                            <div className="flex flex-wrap items-center gap-1.5 ml-1">
                                {savedLineups.slice(0, 4).map(lineup => {
                                    const isNoHesi = lineup.mode === 'nohesi'
                                    return (
                                        <button
                                            key={lineup.id}
                                            type="button"
                                            onClick={() => handleApplySavedLineup(lineup)}
                                            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border text-[10px] font-bold transition-all ${
                                                isNoHesi
                                                    ? 'bg-purple-500/10 border-purple-500/30 text-purple-200 hover:bg-purple-500/25'
                                                    : 'bg-blue-500/10 border-blue-500/30 text-blue-200 hover:bg-blue-500/25'
                                            }`}
                                            title={`Load ${lineup.name}`}
                                        >
                                            {isNoHesi ? <Zap size={10} /> : <Flag size={10} />}
                                            <span className="max-w-[120px] truncate">{lineup.name}</span>
                                        </button>
                                    )
                                })}
                            </div>
                        )}
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                        <button
                            type="button"
                            onClick={() => openAddModal('session')}
                            className="px-3 py-1.5 bg-ridge-brand hover:bg-ridge-brand/90 text-white rounded-xl text-[10px] font-black uppercase tracking-wider flex items-center gap-1 transition-all"
                        >
                            <Plus size={13} /> Add Preset
                        </button>
                        <button
                            type="button"
                            onClick={toggleMinimized}
                            className="px-2.5 py-1.5 bg-white/5 hover:bg-white/10 border border-white/10 rounded-xl text-[10px] font-bold uppercase tracking-wider text-white/60 hover:text-white flex items-center gap-1 transition-all"
                            title={isMinimized ? 'Expand Quick Starts' : 'Minimize Quick Starts'}
                        >
                            {isMinimized ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
                            <span className="hidden sm:inline">{isMinimized ? 'Expand' : 'Minimize'}</span>
                        </button>
                    </div>
                </div>

                {!isMinimized && (
                    <div className="px-4 pb-4 pt-1 border-t border-white/5">
                        {savedLineups.length === 0 ? (
                            <div className="py-6 px-4 text-center bg-black/20 border border-dashed border-white/10 rounded-xl">
                                <p className="text-xs text-white/45 font-bold">No presets saved yet</p>
                                <p className="text-[11px] text-white/30 mt-1">Click Add Preset to save a session or build a custom quick start.</p>
                            </div>
                        ) : (
                            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 mt-2">
                                {savedLineups.map(lineup => {
                                    const isDragging = draggedLineupId === lineup.id
                                    const isDragOver = dragOverLineupId === lineup.id && draggedLineupId !== lineup.id
                                    const isNoHesi = lineup.mode === 'nohesi'
                                    return (
                                        <div
                                            key={lineup.id}
                                            draggable
                                            onDragStart={e => {
                                                setDraggedLineupId(lineup.id)
                                                e.dataTransfer.effectAllowed = 'move'
                                            }}
                                            onDragOver={e => {
                                                e.preventDefault()
                                                e.dataTransfer.dropEffect = 'move'
                                                if (dragOverLineupId !== lineup.id) {
                                                    setDragOverLineupId(lineup.id)
                                                }
                                            }}
                                            onDragLeave={() => {
                                                if (dragOverLineupId === lineup.id) {
                                                    setDragOverLineupId(null)
                                                }
                                            }}
                                            onDrop={e => {
                                                e.preventDefault()
                                                handleDropSavedLineup(lineup.id)
                                            }}
                                            onDragEnd={() => {
                                                setDraggedLineupId(null)
                                                setDragOverLineupId(null)
                                            }}
                                            className={`bg-[#181818] border rounded-xl p-3.5 flex flex-col justify-between transition-all group cursor-grab active:cursor-grabbing ${
                                                isDragging
                                                    ? 'opacity-40 scale-95 border-ridge-brand'
                                                    : isDragOver
                                                    ? 'border-ridge-brand bg-ridge-brand/10 ring-2 ring-ridge-brand/40'
                                                    : 'border-white/10 hover:border-white/20'
                                            }`}
                                        >
                                            <div>
                                                <div className="flex items-center justify-between gap-2 mb-1.5">
                                                    <div className="flex items-center gap-1.5 min-w-0">
                                                        <GripVertical size={13} className="text-white/25 group-hover:text-white/60 shrink-0 transition-colors" />
                                                        <h4 className="font-black text-white text-xs truncate">
                                                            {lineup.name}
                                                        </h4>
                                                    </div>
                                                    <div className="flex items-center gap-1 shrink-0">
                                                        <span
                                                            className={`px-1.5 py-0.5 rounded text-[8px] font-black uppercase tracking-wider border ${
                                                                isNoHesi
                                                                    ? 'bg-purple-500/20 text-purple-300 border-purple-500/35'
                                                                    : 'bg-blue-500/20 text-blue-300 border-blue-500/35'
                                                            }`}
                                                        >
                                                            {isNoHesi ? 'No Hesi' : 'Racing'}
                                                        </span>
                                                        <button
                                                            type="button"
                                                            onClick={() => handleDeleteSavedLineup(lineup.id)}
                                                            className="text-white/30 hover:text-red-400 p-1 rounded transition-colors"
                                                            title="Delete preset"
                                                        >
                                                            <Trash2 size={12} />
                                                        </button>
                                                    </div>
                                                </div>
                                                <div className="text-[11px] text-white/50 flex flex-wrap items-center gap-x-3 gap-y-0.5 pl-5 mb-2.5">
                                                    <span className="uppercase font-bold text-white/75">{lineup.track}</span>
                                                    <span>
                                                        {isNoHesi
                                                            ? `Traffic ${lineup.traffic_density ?? 10}/p`
                                                            : lineup.freeplay
                                                            ? 'Freeplay'
                                                            : `${lineup.race_laps} laps`}
                                                    </span>
                                                    <span>{lineup.car_pool?.length || 0} cars</span>
                                                </div>
                                            </div>

                                            <div className="pt-2 border-t border-white/5 flex justify-end">
                                                <button
                                                    type="button"
                                                    onClick={() => handleApplySavedLineup(lineup)}
                                                    className="px-3 py-1 bg-white/10 hover:bg-emerald-600 text-white text-[10px] font-black uppercase tracking-wider rounded-lg flex items-center gap-1 transition-all"
                                                >
                                                    <Zap size={11} /> Load
                                                </button>
                                            </div>
                                        </div>
                                    )
                                })}
                            </div>
                        )}
                    </div>
                )}
            </div>

            {/* Embedded Session Manager */}
            <GroupManager
                rigs={rigs}
                activeCarPool={carPool}
                activeMapPool={mapPool}
                mapCategories={mapCategories}
                selectedGroupId={selectedGroupId}
                onSelectGroup={setSelectedGroupId}
                onNavigateMaps={onNavigateMaps}
            />

            {/* Modal: Add Quick Start / Saved Lineup */}
            {showAddModal && (
                <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4">
                    <div className="bg-ridge-panel border border-white/20 rounded-2xl p-6 max-w-md w-full shadow-2xl space-y-4">
                        <div className="flex items-center justify-between gap-2">
                            <h3 className="text-sm font-black text-white uppercase tracking-wider flex items-center gap-2">
                                <Sparkles size={16} className="text-ridge-brand" />
                                Add Quick Start Preset
                            </h3>
                            <button
                                type="button"
                                onClick={() => setShowAddModal(false)}
                                className="text-white/40 hover:text-white p-1 rounded"
                            >
                                <X size={16} />
                            </button>
                        </div>

                        <div className="grid grid-cols-2 gap-1 bg-white/5 p-1 rounded-xl border border-white/10">
                            <button
                                type="button"
                                disabled={groups.length === 0}
                                onClick={() => setModalTab('session')}
                                className={`py-1.5 rounded-lg text-[10px] font-black uppercase tracking-wider transition-all disabled:opacity-35 ${
                                    modalTab === 'session'
                                        ? 'bg-ridge-brand text-white'
                                        : 'text-white/55 hover:text-white'
                                }`}
                            >
                                From Session
                            </button>
                            <button
                                type="button"
                                onClick={() => setModalTab('custom')}
                                className={`py-1.5 rounded-lg text-[10px] font-black uppercase tracking-wider transition-all ${
                                    modalTab === 'custom'
                                        ? 'bg-ridge-brand text-white'
                                        : 'text-white/55 hover:text-white'
                                }`}
                            >
                                Create Custom
                            </button>
                        </div>

                        <form onSubmit={handleSavePreset} className="space-y-3">
                            <div>
                                <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                    Preset Name
                                </label>
                                <input
                                    type="text"
                                    required
                                    value={newLineupName}
                                    onChange={e => setNewLineupName(e.target.value)}
                                    placeholder={modalTab === 'custom' && customMode === 'nohesi' ? 'e.g. SRP Heavy Traffic' : 'e.g. GT3 Sprint'}
                                    className="w-full bg-[#181818] border border-white/20 rounded-xl px-3 py-2 text-xs text-white placeholder-white/40 focus:outline-none focus:border-ridge-brand"
                                />
                            </div>

                            {modalTab === 'session' ? (
                                <div>
                                    <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                        Copy From Session
                                    </label>
                                    <select
                                        value={sourceGroupId}
                                        onChange={e => setSourceGroupId(e.target.value)}
                                        className="w-full bg-[#181818] border border-white/20 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-ridge-brand"
                                    >
                                        {groups.map(g => (
                                            <option key={g.id} value={g.id}>
                                                {g.name} ({g.mode === 'nohesi' ? 'No Hesi' : 'Racing'} · {g.track})
                                            </option>
                                        ))}
                                    </select>
                                </div>
                            ) : (
                                <>
                                    <div>
                                        <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                            Session Mode
                                        </label>
                                        <div className="grid grid-cols-2 gap-2">
                                            <button
                                                type="button"
                                                onClick={() => {
                                                    setCustomMode('racing')
                                                    const first = mapCategories.racing[0]
                                                    if (first) setCustomTrack(first)
                                                }}
                                                className={`py-2 rounded-xl border text-xs font-black uppercase tracking-wider flex items-center justify-center gap-1.5 transition-all ${
                                                    customMode === 'racing'
                                                        ? 'bg-blue-500/20 border-blue-400 text-blue-200'
                                                        : 'bg-white/5 border-white/10 text-white/50 hover:text-white'
                                                }`}
                                            >
                                                <Flag size={13} /> Racing
                                            </button>
                                            <button
                                                type="button"
                                                onClick={() => {
                                                    setCustomMode('nohesi')
                                                    const first = mapCategories.nohesi[0]
                                                    if (first) setCustomTrack(first)
                                                }}
                                                className={`py-2 rounded-xl border text-xs font-black uppercase tracking-wider flex items-center justify-center gap-1.5 transition-all ${
                                                    customMode === 'nohesi'
                                                        ? 'bg-purple-500/20 border-purple-400 text-purple-200'
                                                        : 'bg-white/5 border-white/10 text-white/50 hover:text-white'
                                                }`}
                                            >
                                                <Zap size={13} /> No Hesi
                                            </button>
                                        </div>
                                    </div>

                                    <div className="grid grid-cols-2 gap-2.5">
                                        <div>
                                            <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                                Track
                                            </label>
                                            <select
                                                value={customTrack}
                                                onChange={e => setCustomTrack(e.target.value)}
                                                className="w-full bg-[#181818] border border-white/20 rounded-xl px-2.5 py-2 text-xs text-white focus:outline-none focus:border-ridge-brand"
                                            >
                                                {customModeTracks.map(t => (
                                                    <option key={t.id} value={t.id}>{t.name}</option>
                                                ))}
                                                {customModeTracks.length === 0 && (
                                                    <option value="monza">Monza</option>
                                                )}
                                            </select>
                                        </div>
                                        <div>
                                            <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                                Car Preset
                                            </label>
                                            <select
                                                value={customCarPresetId}
                                                onChange={e => setCustomCarPresetId(e.target.value)}
                                                className="w-full bg-[#181818] border border-white/20 rounded-xl px-2.5 py-2 text-xs text-white focus:outline-none focus:border-ridge-brand"
                                            >
                                                <option value="">All Fleet Cars</option>
                                                {carPresets.map(cp => (
                                                    <option key={cp.id} value={cp.id}>{cp.name} ({cp.car_ids.length})</option>
                                                ))}
                                            </select>
                                        </div>
                                    </div>

                                    {customMode === 'nohesi' ? (
                                        <div>
                                            <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                                Traffic Preset
                                            </label>
                                            <div className="grid grid-cols-4 gap-1.5">
                                                {CUSTOM_TRAFFIC_PRESETS.map(tp => (
                                                    <button
                                                        key={tp.id}
                                                        type="button"
                                                        onClick={() => setCustomTrafficPresetId(tp.id)}
                                                        className={`py-1.5 rounded-lg border text-[10px] font-black uppercase tracking-wider transition-all ${
                                                            customTrafficPresetId === tp.id
                                                                ? 'bg-purple-500/25 border-purple-400 text-purple-200'
                                                                : 'bg-white/5 border-white/10 text-white/50 hover:text-white'
                                                        }`}
                                                    >
                                                        {tp.label}
                                                    </button>
                                                ))}
                                            </div>
                                        </div>
                                    ) : (
                                        <div className="grid grid-cols-3 gap-2">
                                            <div>
                                                <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                                    Laps
                                                </label>
                                                <input
                                                    type="number"
                                                    min={1}
                                                    max={200}
                                                    value={customLaps}
                                                    onChange={e => setCustomLaps(Number(e.target.value) || 10)}
                                                    className="w-full bg-[#181818] border border-white/20 rounded-xl px-2.5 py-2 text-xs text-white focus:outline-none focus:border-ridge-brand"
                                                />
                                            </div>
                                            <div>
                                                <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                                    AI Bots
                                                </label>
                                                <select
                                                    value={customAiMode}
                                                    onChange={e => setCustomAiMode(e.target.value as 'off' | 'race')}
                                                    className="w-full bg-[#181818] border border-white/20 rounded-xl px-2 py-2 text-xs text-white focus:outline-none focus:border-ridge-brand"
                                                >
                                                    <option value="off">Off</option>
                                                    <option value="race">AI Bots</option>
                                                </select>
                                            </div>
                                            <div>
                                                <label className="text-white/60 text-[10px] font-bold uppercase block mb-1">
                                                    Bot Count
                                                </label>
                                                <input
                                                    type="number"
                                                    min={1}
                                                    max={30}
                                                    disabled={customAiMode === 'off'}
                                                    value={customAiCount}
                                                    onChange={e => setCustomAiCount(Number(e.target.value) || 6)}
                                                    className="w-full bg-[#181818] border border-white/20 rounded-xl px-2.5 py-2 text-xs text-white disabled:opacity-35 focus:outline-none focus:border-ridge-brand"
                                                />
                                            </div>
                                        </div>
                                    )}
                                </>
                            )}

                            <div className="flex items-center justify-end gap-2 pt-2">
                                <button
                                    type="button"
                                    onClick={() => setShowAddModal(false)}
                                    className="px-4 py-2 bg-white/5 hover:bg-white/10 rounded-xl text-xs font-bold text-white/70"
                                >
                                    Cancel
                                </button>
                                <button
                                    type="submit"
                                    className="px-5 py-2 bg-ridge-brand hover:bg-ridge-brand/90 text-white rounded-xl text-xs font-black uppercase tracking-wider"
                                >
                                    Save Preset
                                </button>
                            </div>
                        </form>
                    </div>
                </div>
            )}
        </div>
    )
}
