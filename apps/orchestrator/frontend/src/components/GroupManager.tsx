import { useState, useEffect, useCallback, useRef } from 'react'
import { Users, Plus, Trash2, UserPlus, UserMinus, Play, Power, Server, Settings, Cpu, Gauge, Cloud, Map, Car, Trophy, Timer, Flag, Sun, Clock, ChevronRight, ChevronDown, Zap, Filter, X, Download, RefreshCw, Eye, Search, AlertTriangle, Check, Volume2, QrCode, EyeOff, GripVertical, Droplets, Send, MessageSquare, Headphones, PhoneOff, ExternalLink } from 'lucide-react'
import { useLiveStream } from '../context/LiveStreamContext'

const VOICE_ROOMS = ['Room 1', 'Room 2', 'Room 3', 'Room 4', 'Room 5', 'Room 6']

interface CarPreset {
    id: string
    name: string
    car_ids: string[]
    description?: string
}


/* ------------------------------------------------------------------ */
/*  Types                                                              */
/* ------------------------------------------------------------------ */

interface RigGroup {
    id: string
    name: string
    mode: 'racing' | 'nohesi' | 'multiplayer' | 'solo'
    rig_ids: string[]
    track: string
    track_layout: string | null
    weather: string
    car_pool: string[]
    ai_count: number
    ai_difficulty: number
    practice_enabled: boolean
    practice_time: number
    qualy_enabled: boolean
    qualy_time: number
    race_enabled: boolean
    race_laps: number
    penalties_enabled: boolean
    unlimited_fuel: boolean
    damage_enabled: boolean
    allow_wrong_way: boolean
    sun_angle: number
    time_mult: number
    session_duration_min: number
    ambient_temp: number
    track_grip: number
    freeplay: boolean
    voice_channel?: string | null
    ai_mode?: 'off' | 'race' | 'traffic'
    traffic_density?: number
    traffic_max_speed_kph?: number
    traffic_aggression?: number
    traffic_two_way?: boolean
    traffic_car_pool?: string[]
    overtake_enabled?: boolean
    overtake_leaderboard_enabled?: boolean
    overtake_hud_style?: 'nohesi' | 'ridge' | 'midnight'
    weather_fx_enabled?: boolean
    rain_grip_reduction?: number
    dynamic_weather?: boolean
    weather_transition_sec?: number
}

const AI_STEPS = [
    { value: 0, label: 'Rookie' },
    { value: 20, label: 'Beginner' },
    { value: 40, label: 'Easy' },
    { value: 60, label: 'Medium' },
    { value: 80, label: 'Hard' },
    { value: 100, label: 'Pro' },
]

const NO_HESI_TRAFFIC_PRESETS = [
    {
        id: 'light',
        label: 'Light',
        subtitle: '6/p · 12 pool',
        density: 6,
        pool: 12,
        maxSpeed: 95,
        aggression: 0.25,
        activeClass: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/45 shadow-lg shadow-emerald-500/10',
    },
    {
        id: 'medium',
        label: 'Medium',
        subtitle: '10/p · 20 pool',
        density: 10,
        pool: 20,
        maxSpeed: 110,
        aggression: 0.50,
        activeClass: 'bg-sky-500/20 text-sky-300 border-sky-500/45 shadow-lg shadow-sky-500/10',
    },
    {
        id: 'heavy',
        label: 'Heavy',
        subtitle: '16/p · 30 pool',
        density: 16,
        pool: 30,
        maxSpeed: 120,
        aggression: 0.75,
        activeClass: 'bg-amber-500/20 text-amber-300 border-amber-500/45 shadow-lg shadow-amber-500/10',
    },
    {
        id: 'dense',
        label: 'Dense',
        subtitle: '24/p · 40 pool',
        density: 24,
        pool: 40,
        maxSpeed: 125,
        aggression: 0.95,
        activeClass: 'bg-ridge-brand/25 text-ridge-brand border-ridge-brand/60 shadow-lg shadow-ridge-brand/10',
    },
] as const

interface ServerInfo {
    group_id: string
    group_name: string
    port: number
    http_port: number
    track: string
    cars: string[]
    status: string
    pid: number | null
    ai_count: number
    ai_difficulty: number
    max_clients: number
    backend?: string
    ai_mode?: string
    udp_plugin_port?: number | null
}

interface PreviewConfigs {
    config: string
    extra_cfg: string
    entry_list: string
    csp_extra_options?: string
}

interface Rig {
    rig_id: string
    ip: string
    status: string
    selected_car?: string | null
    group_id?: string | null
    mode?: string
    mumble_channel?: string | null
}

/* ------------------------------------------------------------------ */
/*  Helper Components                                                  */
/* ------------------------------------------------------------------ */

const SmartNumberInput = ({ value, onChange, min, max, className, placeholder = "0" }: any) => {
    const [local, setLocal] = useState(value?.toString() || '')
    
    // Sync external changes (like presets) into local state, but only if they differ when parsed
    useEffect(() => {
        if (parseInt(local) !== value && local !== '') {
            setLocal(value?.toString() || '0')
        }
    }, [value])

    return (
        <input
            type="number"
            min={min}
            max={max}
            className={className}
            placeholder={placeholder}
            value={local}
            onChange={e => {
                setLocal(e.target.value)
                const parsed = parseInt(e.target.value)
                if (!isNaN(parsed)) {
                    onChange(parsed)
                }
            }}
            onBlur={e => {
                if (e.target.value === '' || isNaN(parseInt(e.target.value))) {
                    setLocal('0')
                    onChange(0)
                }
            }}
            onKeyDown={e => {
                if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
            }}
        />
    )
}

interface CatalogCar { id: string; name: string; brand: string; car_class: string }
interface CatalogTrack {
    id: string
    name: string
    has_ai_spline?: boolean
    ai_spline_valid?: boolean
    ai_spline_mismatch?: string | null
    layouts?: {
        id: string
        name: string
        has_ai_spline?: boolean
        ai_spline_valid?: boolean
        ai_spline_mismatch?: string | null
    }[]
}
interface CatalogWeather { id: string; name: string }
interface TrackAiStatus {
    supported: boolean | null
    hasSplineFile: boolean
    mismatchTrack: string | null
    mismatchFile: string | null
    error: string | null
}

interface GroupManagerProps {
    rigs: Rig[]
    activeCarPool: string[]
    activeMapPool: string[]
    mapCategories?: { racing: string[]; nohesi: string[] }
    selectedGroupId?: string | null
    onSelectGroup?: (groupId: string | null) => void
    onNavigateMaps?: () => void
}

/* ------------------------------------------------------------------ */
/*  Helpers                                                            */
/* ------------------------------------------------------------------ */

const TIME_STEPS = [
    { angle: -112, label: 'Dawn (6:00 AM)' },
    { angle: -88,  label: 'Sunrise (7:30 AM)' },
    { angle: -64,  label: 'Morning (9:00 AM)' },
    { angle: -40,  label: 'Late Morning (10:30 AM)' },
    { angle: -16,  label: 'Midday (12:00 PM)' },
    { angle: 0,    label: 'Early Afternoon (1:00 PM)' },
    { angle: 32,   label: 'Afternoon (3:00 PM)' },
    { angle: 64,   label: 'Late Afternoon (5:00 PM)' },
    { angle: 88,   label: 'Sunset (6:30 PM)' },
    { angle: 112,  label: 'Dusk (8:00 PM)' },
    { angle: 152,  label: 'Night (10:30 PM)' },
    { angle: 176,  label: 'Midnight (12:00 AM)' },
]

const WEATHER_CONSOLIDATION_MAP: Record<string, string> = {
    '0': '1', '1': '1', '2': '1',
    '3': '6', '4': '6', '5': '6', '6': '6',
    '7': '7', '8': '8',
    '9': '19', '10': '19', '11': '19', '12': '19', '13': '19', '14': '19',
    '15': '15', '16': '16', '17': '17', '18': '17', '19': '19',
    '20': '20', '21': '20', '22': '20', '23': '20', '24': '20', '25': '20',
    '26': '8', '27': '8', '28': '8',
    '29': '19', '30': '15', '31': '19', '32': '8',
    'None': '15', 'none': '15', '': '15',
    '0_sun': '15', '1_nosun': '19', '1_light_fog': '20', '2_heavy_fog': '20',
    '2_clouds': '17', '3_clear': '15', '4_mid_clear': '16', '4_mid_clouds': '17',
    '5_light_clouds': '16', '6_heavy_clouds': '19',
}

function normalizeWeatherId(raw?: string | null): string {
    if (!raw) return '15'
    const s = String(raw).trim()
    return WEATHER_CONSOLIDATION_MAP[s] ?? WEATHER_CONSOLIDATION_MAP[s.toLowerCase()] ?? '15'
}

function angleToStepIndex(angle: number): number {
    let best = 0
    let bestDist = Math.abs(angle - TIME_STEPS[0].angle)
    for (let i = 1; i < TIME_STEPS.length; i++) {
        const d = Math.abs(angle - TIME_STEPS[i].angle)
        if (d < bestDist) { best = i; bestDist = d }
    }
    return best
}

/** Strip common AC prefixes (ks_, ac_, etc.) and format for display */
function displayName(id: string): string {
    let name = id
    // Strip common prefixes
    for (const prefix of ['ks_', 'ac_', 'acu_', 'rss_', 'tc_']) {
        if (name.toLowerCase().startsWith(prefix)) {
            name = name.slice(prefix.length)
            break
        }
    }
    // Replace underscores with spaces, title case
    return name.split('_').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ')
}

/* Reusable select wrapper with dropdown arrow */
function Select({ value, onChange, children, className = '' }: {
    value: string, onChange: (e: React.ChangeEvent<HTMLSelectElement>) => void, children: React.ReactNode, className?: string
}) {
    return (
        <div className="relative">
            <select value={value} onChange={onChange}
                className={`w-full bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-xs font-bold outline-none focus:border-ridge-brand appearance-none cursor-pointer pr-7 ${className}`}
            >{children}</select>
            <ChevronDown size={12} className="absolute right-2 top-1/2 -translate-y-1/2 text-white/30 pointer-events-none" />
        </div>
    )
}

interface RigCarSearchPickerProps {
    rigId: string
    selectedCar?: string | null
    availableCars: { id: string; name?: string; brand?: string }[]
    onSelectCar: (carId: string) => void
    hasError?: boolean
    isOpen: boolean
    onToggleOpen: () => void
    onClose: () => void
}

function RigCarSearchPicker({
    selectedCar,
    availableCars,
    onSelectCar,
    hasError = false,
    isOpen,
    onToggleOpen,
    onClose,
}: RigCarSearchPickerProps) {
    const [query, setQuery] = useState('')
    const containerRef = useRef<HTMLDivElement>(null)
    const inputRef = useRef<HTMLInputElement>(null)

    // Close when clicking outside or pressing Escape
    useEffect(() => {
        if (!isOpen) return
        const handleClickOutside = (e: MouseEvent) => {
            if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
                onClose()
            }
        }
        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                onClose()
            }
        }
        document.addEventListener('mousedown', handleClickOutside)
        document.addEventListener('keydown', handleKeyDown)
        return () => {
            document.removeEventListener('mousedown', handleClickOutside)
            document.removeEventListener('keydown', handleKeyDown)
        }
    }, [isOpen, onClose])

    // Focus input on open and reset search query
    useEffect(() => {
        if (isOpen) {
            setQuery('')
            setTimeout(() => inputRef.current?.focus(), 50)
        }
    }, [isOpen])

    const isCarSelected = Boolean(selectedCar && selectedCar !== '' && selectedCar !== 'None')
    const currentDisplayName = isCarSelected ? displayName(selectedCar!) : 'None'

    // Filter available cars based on search query
    const filteredCars = availableCars.filter(car => {
        if (!query.trim()) return true
        const q = query.trim().toLowerCase()
        return (
            displayName(car.id).toLowerCase().includes(q) ||
            car.id.toLowerCase().includes(q) ||
            (car.name && car.name.toLowerCase().includes(q)) ||
            (car.brand && car.brand.toLowerCase().includes(q))
        )
    })

    return (
        <div className={`relative shrink-0 ${isOpen ? 'z-50' : 'z-10'}`} ref={containerRef} style={{ width: '9.5rem' }}>
            <button
                type="button"
                onClick={onToggleOpen}
                style={{ width: '9.5rem', maxWidth: '9.5rem' }}
                className={`w-full flex items-center justify-between gap-1.5 px-2.5 py-1 rounded-lg text-[10px] font-bold transition-all overflow-hidden cursor-pointer select-none ${
                    hasError
                        ? 'bg-red-500/20 border border-red-500 text-red-300 ring-2 ring-red-500/40 animate-pulse'
                        : isCarSelected
                            ? 'bg-white/5 hover:bg-white/10 border border-white/10 hover:border-white/20 text-white'
                            : 'bg-white/5 hover:bg-white/10 border border-white/10 text-white/50 italic'
                }`}
                title={isCarSelected ? currentDisplayName : 'No car selected'}
            >
                <span className="truncate block min-w-0 flex-1 text-left">
                    {hasError && !isCarSelected ? 'None (Required)' : currentDisplayName}
                </span>
                <ChevronDown size={10} className={`text-white/40 shrink-0 transition-transform ${isOpen ? 'rotate-180' : ''}`} />
            </button>

            {isOpen && (
                <div
                    className="absolute left-0 top-full mt-1.5 w-64 bg-[#14151b] border border-white/20 rounded-xl shadow-2xl z-50 flex flex-col overflow-hidden backdrop-blur-xl"
                    style={{ minWidth: '16rem' }}
                >
                    {/* Search input field */}
                    <div className="p-2 border-b border-white/10 flex items-center gap-2 bg-black/40">
                        <Search size={12} className="text-white/40 shrink-0" />
                        <input
                            ref={inputRef}
                            type="text"
                            value={query}
                            onChange={e => setQuery(e.target.value)}
                            onKeyDown={e => {
                                if (e.key === 'Enter') {
                                    if (filteredCars.length > 0) {
                                        onSelectCar(filteredCars[0].id)
                                        onClose()
                                    } else if (!query.trim() || 'none'.includes(query.toLowerCase())) {
                                        onSelectCar('')
                                        onClose()
                                    }
                                }
                            }}
                            placeholder="Type car name..."
                            className="bg-transparent text-xs text-white placeholder-white/30 outline-none w-full"
                        />
                        {query && (
                            <button
                                type="button"
                                onClick={() => setQuery('')}
                                className="text-white/40 hover:text-white text-xs px-1"
                            >
                                <X size={12} />
                            </button>
                        )}
                    </div>

                    {/* Results list */}
                    <div className="max-h-56 overflow-y-auto divide-y divide-white/5 custom-scrollbar">
                        {/* None option */}
                        {(!query.trim() || 'none'.includes(query.toLowerCase())) && (
                            <button
                                type="button"
                                onClick={() => {
                                    onSelectCar('')
                                    onClose()
                                }}
                                className={`w-full text-left px-3 py-1.5 text-xs flex items-center justify-between transition-colors ${
                                    !isCarSelected
                                        ? 'bg-ridge-brand/20 text-ridge-brand font-bold'
                                        : 'text-white/40 hover:bg-white/10 hover:text-white'
                                }`}
                            >
                                <span className="italic">None (No car assigned)</span>
                                {!isCarSelected && <Check size={12} className="text-ridge-brand" />}
                            </button>
                        )}

                        {filteredCars.map(car => {
                            const isSelected = selectedCar === car.id
                            return (
                                <button
                                    key={car.id}
                                    type="button"
                                    onClick={() => {
                                        onSelectCar(car.id)
                                        onClose()
                                    }}
                                    className={`w-full text-left px-3 py-1.5 text-xs flex items-center justify-between transition-colors ${
                                        isSelected
                                            ? 'bg-ridge-brand text-white font-bold'
                                            : 'text-white/80 hover:bg-white/10 hover:text-white'
                                    }`}
                                    title={displayName(car.id)}
                                >
                                    <span className="truncate pr-2">{displayName(car.id)}</span>
                                    {isSelected && <Check size={12} className="shrink-0" />}
                                </button>
                            )
                        })}

                        {filteredCars.length === 0 && (!query.trim() || !'none'.includes(query.toLowerCase())) && (
                            <div className="p-3 text-center text-xs text-white/30">
                                No matching cars found
                            </div>
                        )}
                    </div>
                </div>
            )}
        </div>
    )
}

/* Reusable slider row with min/max/label and editable value */
function SliderRow({ label, icon: Icon, value, min, max, step, unit, onChange }: {
    label: string, icon: any, value: number, min: number, max: number, step?: number, unit: string,
    onChange: (v: number) => void
}) {
    const [editing, setEditing] = useState(false)
    const [editVal, setEditVal] = useState(String(value))

    const commitEdit = () => {
        setEditing(false)
        let v = parseFloat(editVal)
        if (isNaN(v)) v = value
        v = Math.max(min, Math.min(max, v))
        setEditVal(String(v))
        onChange(v)
    }

    return (
        <div className="flex items-center gap-3 min-w-0">
            <label className="flex items-center gap-1 text-[9px] uppercase font-black text-white/50 tracking-widest w-28 whitespace-nowrap shrink-0">
                <Icon size={9} className="shrink-0" /> {label}
            </label>
            <span className="text-[8px] text-white/25 font-mono tabular-nums w-6 text-right shrink-0">{min}</span>
            <input type="range" min={min} max={max} step={step || 1} value={value}
                onChange={e => onChange(parseFloat(e.target.value))}
                className="flex-1 min-w-[80px] accent-ridge-brand cursor-pointer h-1" />
            <span className="text-[8px] text-white/25 font-mono tabular-nums w-6 shrink-0">{max}</span>
            {editing ? (
                <input
                    type="text"
                    value={editVal}
                    onChange={e => setEditVal(e.target.value)}
                    onBlur={commitEdit}
                    onKeyDown={e => e.key === 'Enter' && commitEdit()}
                    autoFocus
                    className="w-16 shrink-0 text-right bg-white/10 border border-ridge-brand/50 rounded px-1.5 py-0.5 text-xs font-black tabular-nums outline-none"
                />
            ) : (
                <span
                    onClick={() => { setEditVal(String(value)); setEditing(true) }}
                    className="text-xs font-black tabular-nums w-16 shrink-0 text-right text-white/70 cursor-text hover:text-ridge-brand transition-colors whitespace-nowrap"
                >{value}{unit}</span>
            )}
        </div>
    )
}

/* ------------------------------------------------------------------ */
/*  Component                                                          */
/* ------------------------------------------------------------------ */

export default function GroupManager({
    rigs,
    activeCarPool,
    activeMapPool,
    mapCategories: mapCategoriesProp,
    selectedGroupId: controlledGroupId,
    onSelectGroup,
    onNavigateMaps,
}: GroupManagerProps) {
    const { adminComms, refresh: refreshLiveStream } = useLiveStream()
    const [groups, setGroups] = useState<RigGroup[]>([])
    const [servers, setServers] = useState<ServerInfo[]>([])
    const [internalSelectedGroupId, setInternalSelectedGroupId] = useState<string | null>(null)
    const selectedGroupId = controlledGroupId !== undefined ? controlledGroupId : internalSelectedGroupId
    const setSelectedGroupId = useCallback(
        (id: string | null) => {
            if (onSelectGroup) onSelectGroup(id)
            if (controlledGroupId === undefined) setInternalSelectedGroupId(id)
        },
        [onSelectGroup, controlledGroupId]
    )
    const [newGroupName, setNewGroupName] = useState('')
    const [newGroupMode, setNewGroupMode] = useState<'racing' | 'nohesi'>('racing')
    const [localMapCategories, setLocalMapCategories] = useState<{ racing: string[]; nohesi: string[] }>({ racing: [], nohesi: [] })
    const mapCategories = mapCategoriesProp || localMapCategories
    const [showAllMaps, setShowAllMaps] = useState<boolean>(false)
    const [commsActionBusy, setCommsActionBusy] = useState(false)
    const [groupCommsNotice, setGroupCommsNotice] = useState<{
        text: string
        mumbleUrl?: string
        downloadUrl?: string
    } | null>(null)

    // Catalogs from backend
    const [cars, setCars] = useState<CatalogCar[]>([])
    const [tracks, setTracks] = useState<CatalogTrack[]>([])
    const [weather, setWeather] = useState<CatalogWeather[]>([])

    // Car filters (preset category)
    const [carPresets, setCarPresets] = useState<CarPreset[]>([])
    const [filterPreset, setFilterPreset] = useState<string>('')
    const [unassignedRigErrors, setUnassignedRigErrors] = useState<string[]>([])
    const [rigCarOverrides, setRigCarOverrides] = useState<Record<string, string>>({})
    const [openPickerRigId, setOpenPickerRigId] = useState<string | null>(null)

    // Preview Config modal state
    const [previewConfig, setPreviewConfig] = useState<PreviewConfigs | null>(null)
    const [previewTab, setPreviewTab] = useState<'server_cfg' | 'extra_cfg' | 'entry_list' | 'csp_extra_options'>('server_cfg')

    // Track AI spline availability & live server control state
    const [trackAiStatus, setTrackAiStatus] = useState<TrackAiStatus>({
        supported: null,
        hasSplineFile: false,
        mismatchTrack: null,
        mismatchFile: null,
        error: null,
    })
    const [trackAiRefreshNonce, setTrackAiRefreshNonce] = useState(0)
    const [adminBroadcast, setAdminBroadcast] = useState('')
    const [liveActionNotice, setLiveActionNotice] = useState<string | null>(null)

    // Spectator state
    const [spectatorGroupId, setSpectatorGroupId] = useState<string | null>(null)
    const [spectatorLoading, setSpectatorLoading] = useState(false)
    const [directorMode, setDirectorMode] = useState<'auto' | 'leader' | 'action' | 'manual'>('auto')
    const [groupQrShowingMap, setGroupQrShowingMap] = useState<Record<string, boolean>>({})
    const [draggedGroupId, setDraggedGroupId] = useState<string | null>(null)
    const [dragOverGroupId, setDragOverGroupId] = useState<string | null>(null)

    useEffect(() => {
        setUnassignedRigErrors([])
        setOpenPickerRigId(null)
        setShowAllMaps(false)
    }, [selectedGroupId])

    useEffect(() => {
        if (mapCategoriesProp) return
        fetch('/api/map_categories')
            .then(r => (r.ok ? r.json() : null))
            .then(data => {
                if (data && typeof data === 'object') {
                    setLocalMapCategories({
                        racing: Array.isArray(data.racing) ? data.racing : [],
                        nohesi: Array.isArray(data.nohesi) ? data.nohesi : [],
                    })
                }
            })
            .catch(() => {})
    }, [mapCategoriesProp])


    /* ---- Data fetching ---- */

    const fetchGroups = useCallback(async () => {
        try {
            const res = await fetch('/api/groups/')
            const data = await res.json()
            if (Array.isArray(data)) {
                setGroups(prev => {
                    const nj = JSON.stringify(data)
                    return nj !== JSON.stringify(prev) ? data : prev
                })
            }
        } catch { /* offline */ }
    }, [])

    const fetchServers = useCallback(async () => {
        try {
            const res = await fetch('/api/server/list')
            const data = await res.json()
            if (Array.isArray(data)) {
                setServers(prev => {
                    const nj = JSON.stringify(data)
                    return nj !== JSON.stringify(prev) ? data : prev
                })
            }
        } catch { /* offline */ }
    }, [])

    const fetchCarPresets = useCallback(async () => {
        let loaded: CarPreset[] = []
        try {
            const res = await fetch('/api/car_presets')
            if (res.ok) {
                const data = await res.json()
                if (Array.isArray(data) && data.length > 0) {
                    loaded = data.map((p: any) => ({
                        id: p.id,
                        name: p.name,
                        car_ids: p.car_ids || p.cars || [],
                        description: p.description || '',
                    }))
                }
            }
        } catch { /* offline */ }
        if (loaded.length === 0) {
            const saved = localStorage.getItem('corsa_car_presets')
            if (saved) {
                try {
                    const parsed = JSON.parse(saved)
                    if (Array.isArray(parsed)) loaded = parsed
                } catch {}
            }
        }
        setCarPresets(loaded)
        setFilterPreset(prev => {
            if (prev && loaded.some(p => p.id === prev)) return prev
            return loaded.length > 0 ? loaded[0].id : ''
        })
    }, [])

    const fetchCatalogs = useCallback(async () => {
        try {
            const res = await fetch('/api/catalogs')
            const data = await res.json()
            setCars(data.cars || [])
            setTracks(data.tracks || [])
            setWeather(data.weather || [])
        } catch { /* offline */ }
    }, [])

    useEffect(() => {
        fetchGroups(); fetchServers(); fetchCatalogs(); fetchCarPresets()
        const interval = setInterval(() => { fetchGroups(); fetchServers() }, 3000)
        return () => clearInterval(interval)
    }, [fetchGroups, fetchServers, fetchCatalogs, fetchCarPresets])

    /* ---- Spectator ---- */

    const fetchSpectatorStatus = useCallback(async () => {
        try {
            const res = await fetch('/api/server/spectate/status')
            if (res.ok) {
                const data = await res.json()
                setSpectatorGroupId(data.active ? (data.group_id ?? null) : null)
            }
        } catch { /* offline */ }
    }, [])

    useEffect(() => {
        fetchSpectatorStatus()
        const t = setInterval(fetchSpectatorStatus, 5000)
        return () => clearInterval(t)
    }, [fetchSpectatorStatus])

    const toggleSpectate = async (groupId: string) => {
        setSpectatorLoading(true)
        try {
            if (spectatorGroupId === groupId) {
                // Stop spectating
                await fetch('/api/server/spectate/stop', { method: 'POST' })
                setSpectatorGroupId(null)
            } else {
                // Start spectating this group
                const res = await fetch(
                    `/api/server/spectate/${groupId}?monitor=1&director_mode=${encodeURIComponent(directorMode)}&camera_mode=mix`,
                    { method: 'POST' }
                )
                const data = await res.json()
                if (data.status === 'success') {
                    setSpectatorGroupId(groupId)
                } else {
                    alert(`Spectate failed: ${data.message}`)
                }
            }
        } catch (e) {
            console.error(e)
        } finally {
            setSpectatorLoading(false)
        }
    }

    /* ---- Group CRUD ---- */


    const createGroup = async () => {
        if (!newGroupName.trim()) return
        const res = await fetch('/api/groups/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: newGroupName, mode: newGroupMode })
        })
        const created = await res.json()
        setNewGroupName('')
        fetchGroups()
        if (created.id) setSelectedGroupId(created.id)
    }

    const deleteGroup = async (groupId: string) => {
        await fetch(`/api/groups/${groupId}`, { method: 'DELETE' })
        if (selectedGroupId === groupId) setSelectedGroupId(null)
        fetchGroups()
    }

    const handleDropGroup = async (targetGroupId: string) => {
        if (!draggedGroupId || draggedGroupId === targetGroupId) {
            setDraggedGroupId(null)
            setDragOverGroupId(null)
            return
        }
        const fromIdx = groups.findIndex(g => g.id === draggedGroupId)
        const toIdx = groups.findIndex(g => g.id === targetGroupId)
        if (fromIdx === -1 || toIdx === -1) {
            setDraggedGroupId(null)
            setDragOverGroupId(null)
            return
        }
        const reordered = [...groups]
        const [moved] = reordered.splice(fromIdx, 1)
        reordered.splice(toIdx, 0, moved)
        setGroups(reordered)
        setDraggedGroupId(null)
        setDragOverGroupId(null)
        try {
            await fetch('/api/groups/reorder', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ group_ids: reordered.map(g => g.id) }),
            })
        } catch (e) {
            console.error('Failed to reorder groups:', e)
        }
    }

    const updateGroup = async (groupId: string, updates: Partial<RigGroup>) => {
        await fetch(`/api/groups/${groupId}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(updates)
        })
        fetchGroups()
    }

    const addRigToGroup = async (groupId: string, rigId: string) => {
        setUnassignedRigErrors(prev => prev.filter(id => id !== rigId))
        await fetch(`/api/groups/${groupId}/rigs`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ rig_id: rigId })
        })
        const group = groups.find(g => g.id === groupId)
        if (group?.voice_channel) {
            setRigVoice(rigId, group.voice_channel)
        }
        const runningSrv = servers.find(s => s.group_id === groupId && s.status === 'running')
        if (runningSrv) {
            const currentCar = getRigCar(rigId)
            if ((!currentCar || currentCar === 'None') && runningSrv.cars.length > 0) {
                await setRigCar(rigId, runningSrv.cars[0])
            }
            setLiveActionNotice(`Added ${rigId} to live session — click Join on ${rigId} to drop them back in.`)
            setTimeout(() => setLiveActionNotice(null), 5000)
        }
        fetchGroups()
    }

    const removeRigFromGroup = async (groupId: string, rigId: string) => {
        await fetch(`/api/groups/${groupId}/rigs/${rigId}`, { method: 'DELETE' })
        fetchGroups()
    }

    const getRigCar = (rigId: string): string => {
        if (rigId in rigCarOverrides) {
            return rigCarOverrides[rigId]
        }
        const rig = rigs.find(r => r.rig_id === rigId)
        return rig?.selected_car || ''
    }

    const setRigCar = async (rigId: string, carId: string) => {
        const normalizedCar = carId === 'None' ? '' : carId
        setRigCarOverrides(prev => ({ ...prev, [rigId]: normalizedCar }))
        if (normalizedCar) {
            setUnassignedRigErrors(prev => prev.filter(id => id !== rigId))
        }
        try {
            await fetch(`/api/rigs/${rigId}/status`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ selected_car: normalizedCar })
            })
        } catch (e) {
            console.error(e)
        }
    }

    const setRigVoice = async (rigId: string, channel: string) => {
        try {
            if (!channel || channel === 'none') {
                await fetch('/api/mumble/unassign', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ rig_id: rigId }),
                })
            } else {
                await fetch('/api/mumble/assign', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ rig_id: rigId, channel }),
                })
            }
        } catch (e) {
            console.error('Failed to assign voice room:', e)
        }
    }

    /* ---- Group commands ---- */

    const sendGroupCommand = async (groupId: string, action: string) => {
        const group = groups.find(g => g.id === groupId)
        if (!group) return
        const aiBlocked = group.id === selectedGroupId && trackAiStatus.supported === false
        await fetch(`/api/command/group/${groupId}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                rig_id: 'GROUP',
                action,
                track: group.track,
                weather: group.weather,
                practice_time: group.practice_time,
                qualy_time: group.qualy_time,
                race_laps: group.race_laps,
                ai_count: group.mode === 'nohesi' ? group.ai_count : ((group.ai_mode ?? 'off') === 'off' || aiBlocked ? 0 : group.ai_count),
                ai_difficulty: group.ai_difficulty,
                car_pool: group.car_pool.length > 0 ? group.car_pool : activeCarPool,
                use_server: group.mode !== 'solo',
                freeplay: group.freeplay ?? false,
            })
        })
    }

    const sendRigCommand = async (groupId: string, rigId: string, action: string) => {
        const group = groups.find(g => g.id === groupId)
        if (!group) return
        const aiBlocked = group.id === selectedGroupId && trackAiStatus.supported === false
        await fetch(`/api/command`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                rig_id: rigId,
                action,
                track: group.track,
                track_layout: group.track_layout || null,
                weather: normalizeWeatherId(group.weather),
                practice_time: group.practice_time,
                qualy_time: group.qualy_time,
                race_laps: group.race_laps,
                ai_count: group.mode === 'nohesi' ? group.ai_count : ((group.ai_mode ?? 'off') === 'off' || aiBlocked ? 0 : group.ai_count),
                ai_difficulty: group.ai_difficulty,
                car_pool: group.car_pool.length > 0 ? group.car_pool : activeCarPool,
                use_server: group.mode !== 'solo',
                sun_angle: group.sun_angle,
                time_mult: group.time_mult,
                ambient_temp: group.ambient_temp,
                track_grip: group.track_grip,
                penalties_enabled: group.penalties_enabled,
                allow_wrong_way: group.allow_wrong_way,
                freeplay: group.freeplay ?? false,
            })
        })
    }

    const startServerForGroup = async (groupId: string): Promise<boolean> => {
        const group = groups.find(g => g.id === groupId)
        if (!group) return false
        const rigCarsMap: Record<string, string> = {}
        for (const rid of group.rig_ids) {
            const c = getRigCar(rid)
            if (c && c !== '' && c !== 'None') {
                rigCarsMap[rid] = c
            }
        }
        const isNoHesi = group.mode === 'nohesi'
        const effMode = isNoHesi ? 'traffic' : (group.ai_mode === 'race' ? 'race' : 'off')
        const effAiCount = effMode === 'off'
            ? 0
            : (group.ai_count > 0 ? group.ai_count : (effMode === 'traffic' ? (group.traffic_density ?? 10) : 0))
        const spareSlots = Math.max(4, Math.min(6, group.rig_ids.length))
        const res = await fetch('/api/server/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                group_id: groupId,
                track: group.track,
                track_layout: group.track_layout || null,
                cars: group.car_pool.length > 0 ? group.car_pool : activeCarPool,
                race_laps: group.race_laps,
                practice_time: group.practice_time,
                qualy_time: group.qualy_time,
                weather: group.weather,
                max_clients: group.rig_ids.length + spareSlots + effAiCount,
                ai_count: group.ai_count,
                ai_difficulty: group.ai_difficulty,
                sun_angle: group.sun_angle,
                time_mult: group.time_mult,
                ai_mode: effMode,
                traffic_density: group.traffic_density ?? 10,
                traffic_max_speed_kph: group.traffic_max_speed_kph ?? 100,
                traffic_aggression: group.traffic_aggression ?? 0.5,
                traffic_two_way: group.traffic_two_way ?? false,
                traffic_car_pool: group.traffic_car_pool ?? [],
                overtake_enabled: isNoHesi ? (group.overtake_enabled ?? true) : false,
                overtake_leaderboard_enabled: group.overtake_leaderboard_enabled ?? true,
                overtake_hud_style: group.overtake_hud_style ?? 'nohesi',
                rig_cars: rigCarsMap,
                weather_fx_enabled: group.weather_fx_enabled ?? true,
                rain_grip_reduction: group.rain_grip_reduction ?? 0.15,
                dynamic_weather: group.dynamic_weather ?? false,
                weather_transition_sec: group.weather_transition_sec ?? 180,
                freeplay: group.freeplay ?? false,
            })
        })
        const data = await res.json()
        fetchServers()
        if (data.status === 'success' && data.ai_warning) {
            setLiveActionNotice(data.ai_warning)
            setTimeout(() => setLiveActionNotice(null), 6000)
        }
        if (data.status === 'error') {
            let msg = `Server failed: ${data.message}\n`

            // Show cars that likely caused the crash
            if (data.problem_cars?.length) {
                msg += `\n⚠️ PROBLEM CARS (found in crash log):\n`
                msg += data.problem_cars.map((c: string) => `  • ${c}`).join('\n')
            }

            // Show cars rejected during validation
            if (data.rejected_cars?.length) {
                msg += `\n\n❌ REJECTED CARS (not on disk):\n`
                msg += data.rejected_cars.map((c: {id: string, reason: string}) => `  • ${c.id} — ${c.reason}`).join('\n')
            }

            // Show validated cars for reference
            if (data.validated_cars?.length) {
                msg += `\n\n✅ Valid cars (${data.validated_cars.length}): ${data.validated_cars.slice(0, 10).join(', ')}${data.validated_cars.length > 10 ? '...' : ''}`
            }

            // Raw log snippet at the end
            if (data.server_log) {
                msg += `\n\n── Server Log (last 300 chars) ──\n${data.server_log.slice(-300)}`
            }

            alert(msg)
            return false
        }
        return true
    }

    const stopServerForGroup = async (groupId: string) => {
        await fetch(`/api/server/stop/${groupId}`, { method: 'POST' })
        fetchServers()
    }

    const pushLiveWeather = async (groupId: string, weatherId: string, transitionSec: number = 0) => {
        try {
            const res = await fetch(`/api/server/${groupId}/weather`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ weather: weatherId, transition_sec: transitionSec }),
            })
            const data = await res.json()
            setLiveActionNotice(data.status === 'success' ? 'Live weather command sent' : (data.message || 'Failed to push weather'))
            setTimeout(() => setLiveActionNotice(null), 3500)
        } catch {
            setLiveActionNotice('Failed to reach server for live weather')
            setTimeout(() => setLiveActionNotice(null), 3500)
        }
    }

    const sendAdminBroadcast = async (groupId: string) => {
        const msg = adminBroadcast.trim()
        if (!msg) return
        try {
            const res = await fetch(`/api/server/${groupId}/chat`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message: msg }),
            })
            const data = await res.json()
            if (data.status === 'success') {
                setAdminBroadcast('')
                setLiveActionNotice('Broadcast sent to server')
            } else {
                setLiveActionNotice(data.message || 'Broadcast failed')
            }
            setTimeout(() => setLiveActionNotice(null), 3500)
        } catch {
            setLiveActionNotice('Failed to reach server for broadcast')
            setTimeout(() => setLiveActionNotice(null), 3500)
        }
    }

    /* ---- Derived data ---- */

    const assignedRigIds = new Set(groups.flatMap(g => g.rig_ids))
    const unassignedRigs = rigs.filter(r => !assignedRigIds.has(r.rig_id))
    const getServerForGroup = (gid: string) => servers.find(s => s.group_id === gid)
    const selectedGroup = groups.find(g => g.id === selectedGroupId) || null
    const selectedServer = selectedGroupId ? getServerForGroup(selectedGroupId) : null
    const isSelectedServerRunning = selectedServer?.status === 'running'

    // Keep Car Preset dropdown synced with the selected group's persisted car_pool
    useEffect(() => {
        if (!selectedGroup) {
            setFilterPreset('')
            return
        }
        const groupPoolKey = JSON.stringify([...(selectedGroup.car_pool || [])].sort())
        if (!selectedGroup.car_pool || selectedGroup.car_pool.length === 0) {
            setFilterPreset('')
            return
        }
        const match = carPresets.find(
            p => JSON.stringify([...(p.car_ids || [])].sort()) === groupPoolKey
        )
        setFilterPreset(match ? match.id : '')
    }, [selectedGroup?.id, selectedGroup?.car_pool, carPresets])

    // Keep track_layout valid and AI-capable when switching tracks or loading catalogs
    useEffect(() => {
        if (!selectedGroup || tracks.length === 0) return
        const catTrack = tracks.find(t => t.id === selectedGroup.track)
        if (!catTrack) return
        const layouts = catTrack.layouts || []
        const currentLayout = (selectedGroup.track_layout || '').trim()
        if (layouts.length === 0) {
            if (currentLayout) {
                updateGroup(selectedGroup.id, { track_layout: '' })
            }
            return
        }
        const exists = Boolean(currentLayout && layouts.some(l => l.id === currentLayout))
        if (!exists) {
            const preferred = layouts.find(l => (l.ai_spline_valid ?? l.has_ai_spline) !== false) ?? layouts[0]
            if (preferred && preferred.id !== currentLayout) {
                updateGroup(selectedGroup.id, { track_layout: preferred.id })
            }
        }
    }, [selectedGroup?.id, selectedGroup?.track, selectedGroup?.track_layout, tracks])

    // Track AI spline validation for selected track + layout
    useEffect(() => {
        if (!selectedGroup?.track) {
            setTrackAiStatus({
                supported: null,
                hasSplineFile: false,
                mismatchTrack: null,
                mismatchFile: null,
                error: null,
            })
            return
        }
        const trackId = selectedGroup.track
        const layoutId = selectedGroup.track_layout || ''
        const catTrack = tracks.find(t => t.id === trackId)
        const layoutObj = catTrack?.layouts?.find(l => l.id === layoutId)
        const fallbackSupported =
            layoutObj?.ai_spline_valid ??
            layoutObj?.has_ai_spline ??
            catTrack?.ai_spline_valid ??
            catTrack?.has_ai_spline ??
            null
        const fallbackMismatch = layoutObj?.ai_spline_mismatch ?? catTrack?.ai_spline_mismatch ?? null
        const fallbackStatus: TrackAiStatus = {
            supported: fallbackSupported,
            hasSplineFile: Boolean(fallbackSupported || fallbackMismatch),
            mismatchTrack: fallbackMismatch,
            mismatchFile: null,
            error: null,
        }

        let cancelled = false
        const url = layoutId
            ? `/api/tracks/${encodeURIComponent(trackId)}/${encodeURIComponent(layoutId)}/ai-support`
            : `/api/tracks/${encodeURIComponent(trackId)}/ai-support`
        fetch(url)
            .then(r => r.ok ? r.json() : null)
            .then(data => {
                if (cancelled) return
                if (data && data.tracks_dir_found) {
                    setTrackAiStatus({
                        supported: Boolean(
                            data.ai_spline_valid ?? (data.has_ai_spline && !data.ai_spline_mismatch)
                        ),
                        hasSplineFile: Boolean(data.has_ai_spline),
                        mismatchTrack: data.ai_spline_mismatch || null,
                        mismatchFile: data.ai_spline_mismatch_file || null,
                        error: data.ai_spline_error || null,
                    })
                } else {
                    setTrackAiStatus(fallbackStatus)
                }
            })
            .catch(() => {
                if (!cancelled) setTrackAiStatus(fallbackStatus)
            })
        return () => { cancelled = true }
    }, [selectedGroup?.track, selectedGroup?.track_layout, tracks, trackAiRefreshNonce])

    /* ---- Render ---- */

    return (
        <div className="flex flex-col lg:flex-row items-start rounded-2xl border border-white/10 bg-black/20">
            {/* ===== LEFT SIDEBAR — Group List ===== */}
            <div className="w-full lg:w-60 xl:w-64 border-b lg:border-b-0 lg:border-r border-white/10 bg-black/20 flex flex-col shrink-0 lg:sticky lg:top-0 lg:max-h-[calc(100vh-120px)]">
                {/* Create session */}
                <div className="p-4 border-b border-white/10">
                    <div className="flex gap-2 mb-2">
                        <input
                            type="text"
                            placeholder="New session..."
                            value={newGroupName}
                            onChange={e => setNewGroupName(e.target.value)}
                            onKeyDown={e => e.key === 'Enter' && createGroup()}
                            className="flex-1 bg-white/5 border border-white/10 rounded-lg px-3 py-2 outline-none focus:border-ridge-brand transition-all font-bold text-xs"
                        />
                        <button
                            onClick={createGroup}
                            disabled={!newGroupName.trim()}
                            className="bg-ridge-brand hover:bg-orange-600 disabled:opacity-30 disabled:cursor-not-allowed p-2 rounded-lg transition-all"
                        >
                            <Plus size={14} />
                        </button>
                    </div>
                    <div className="grid grid-cols-2 gap-1 bg-white/5 p-0.5 rounded-lg border border-white/10">
                        <button
                            type="button"
                            onClick={() => setNewGroupMode('racing')}
                            className={`py-1.5 rounded-md text-[10px] font-black uppercase tracking-wider flex items-center justify-center gap-1 transition-all ${
                                newGroupMode === 'racing'
                                    ? 'bg-blue-500/25 text-blue-200 border border-blue-400/50'
                                    : 'text-white/45 hover:text-white/80 border border-transparent'
                            }`}
                        >
                            <Flag size={10} /> Racing
                        </button>
                        <button
                            type="button"
                            onClick={() => setNewGroupMode('nohesi')}
                            className={`py-1.5 rounded-md text-[10px] font-black uppercase tracking-wider flex items-center justify-center gap-1 transition-all ${
                                newGroupMode === 'nohesi'
                                    ? 'bg-purple-500/25 text-purple-200 border border-purple-400/50'
                                    : 'text-white/45 hover:text-white/80 border border-transparent'
                            }`}
                        >
                            <Zap size={10} /> No Hesi
                        </button>
                    </div>
                </div>

                {/* Group list */}
                <div className="flex-1 overflow-y-auto">
                    {groups.map(group => {
                        const serverInfo = getServerForGroup(group.id)
                        const isActive = selectedGroupId === group.id
                        const isRunning = serverInfo?.status === 'running'
                        const isLive = group.rig_ids.some(rid => rigs.find(r => r.rig_id === rid && r.status === 'racing'))
                        const isDragging = draggedGroupId === group.id
                        const isDragOver = dragOverGroupId === group.id && draggedGroupId !== group.id
                        return (
                            <button
                                key={group.id}
                                draggable
                                onDragStart={e => {
                                    setDraggedGroupId(group.id)
                                    e.dataTransfer.effectAllowed = 'move'
                                }}
                                onDragOver={e => {
                                    e.preventDefault()
                                    e.dataTransfer.dropEffect = 'move'
                                    if (dragOverGroupId !== group.id) {
                                        setDragOverGroupId(group.id)
                                    }
                                }}
                                onDragLeave={() => {
                                    if (dragOverGroupId === group.id) {
                                        setDragOverGroupId(null)
                                    }
                                }}
                                onDrop={e => {
                                    e.preventDefault()
                                    handleDropGroup(group.id)
                                }}
                                onDragEnd={() => {
                                    setDraggedGroupId(null)
                                    setDragOverGroupId(null)
                                }}
                                onClick={() => setSelectedGroupId(group.id)}
                                className={`w-full text-left p-4 border-b border-white/5 transition-all group cursor-grab active:cursor-grabbing ${
                                    isDragging
                                        ? 'opacity-40 bg-ridge-brand/10'
                                        : isDragOver
                                            ? 'bg-ridge-brand/20 border-t-2 border-t-ridge-brand'
                                            : isActive
                                                ? 'bg-ridge-brand/10 border-l-2 border-l-ridge-brand'
                                                : 'hover:bg-white/5 border-l-2 border-l-transparent'
                                }`}
                            >
                                <div className="flex items-center justify-between">
                                    <div className="flex items-center gap-1.5 min-w-0">
                                        <GripVertical size={13} className="text-white/20 group-hover:text-white/50 shrink-0 transition-colors" />
                                        {isRunning && <div className="w-2 h-2 rounded-full bg-green-500 animate-pulse shrink-0" />}
                                        <span className="font-black italic text-sm uppercase tracking-tight truncate">{group.name}</span>
                                    </div>
                                    <div className="flex items-center gap-1.5 shrink-0">
                                        <span className={`px-1.5 py-0.5 rounded text-[7px] font-black uppercase tracking-widest ${group.mode === 'nohesi'
                                                ? 'bg-purple-500/20 text-purple-300 border border-purple-500/35'
                                                : 'bg-blue-500/20 text-blue-300 border border-blue-500/35'
                                            }`}>{group.mode === 'nohesi' ? 'NO HESI' : 'RACING'}</span>
                                        {isLive && (
                                            <span className="px-1.5 py-0.5 rounded text-[7px] font-black uppercase tracking-widest bg-red-500/20 text-red-400 border border-red-500/30 flex items-center gap-1 animate-pulse">
                                                <div className="w-1.5 h-1.5 rounded-full bg-red-500" /> LIVE
                                            </span>
                                        )}
                                        <ChevronRight size={12} className="text-white/25" />
                                    </div>
                                </div>
                                <div className="text-[9px] text-white/40 font-mono mt-1">
                                    {group.mode === 'nohesi'
                                        ? `${group.rig_ids.length} rigs · Traffic ${group.traffic_density ?? 10}/p`
                                        : `${group.rig_ids.length} rigs · ${group.ai_mode === 'race' ? `${group.ai_count} bots` : 'Human only'} · ${group.freeplay ? 'Freeplay' : `${group.race_laps} laps`}`}
                                </div>
                            </button>
                        )
                    })}
                    {groups.length === 0 && (
                        <div className="p-8 text-center">
                            <Users size={32} className="mx-auto mb-3 text-white/10" />
                            <p className="text-xs text-white/30 font-bold uppercase">No sessions</p>
                        </div>
                    )}
                </div>

                {/* Unassigned rigs tray */}
                {unassignedRigs.length > 0 && (
                    <div className="border-t border-white/10 p-3">
                        <h4 className="text-[9px] text-white/40 font-black uppercase tracking-widest mb-2 flex items-center gap-1.5">
                            <UserPlus size={10} className="text-amber-400" /> Unassigned ({unassignedRigs.length})
                        </h4>
                        <div className="flex flex-wrap gap-1.5">
                            {unassignedRigs.map(rig => (
                                <div
                                    key={rig.rig_id}
                                    className="bg-black/30 px-2 py-1 rounded-lg border border-white/5 text-[9px] font-bold flex items-center gap-1.5 cursor-pointer hover:border-ridge-brand/30 transition-all"
                                    onClick={() => selectedGroupId && addRigToGroup(selectedGroupId, rig.rig_id)}
                                    title={selectedGroupId ? `Click to add to selected group` : 'Select a group first'}
                                >
                                    <div className={`w-1.5 h-1.5 rounded-full ${rig.status === 'racing' ? 'bg-ridge-brand' : 'bg-white/20'}`} />
                                    {rig.rig_id}
                                </div>
                            ))}
                        </div>
                    </div>
                )}
            </div>

            {/* ===== RIGHT PANEL — Selected Group Detail ===== */}
            <div className="flex-1 min-w-0 w-full">
                {selectedGroup ? (
                    <div className="p-4 xl:p-5 space-y-4 max-w-5xl">
                        {/* Group Header + Actions */}
                        <div className="flex flex-wrap items-center justify-between gap-3">
                            <div className="flex items-center gap-3 flex-wrap min-w-0">
                                <h2 className="text-2xl font-black italic uppercase tracking-tighter flex items-center gap-3 flex-wrap min-w-0">
                                    {selectedGroup.name}
                                    <span className={`px-2 py-0.5 rounded text-[8px] font-black uppercase tracking-widest ${selectedGroup.mode === 'nohesi'
                                            ? 'bg-purple-500/20 text-purple-300 border border-purple-500/35'
                                            : 'bg-blue-500/20 text-blue-300 border border-blue-500/35'
                                        }`}>{selectedGroup.mode === 'nohesi' ? 'NO HESI' : 'RACING'}</span>
                                    {isSelectedServerRunning && (
                                        <span className="px-2 py-0.5 rounded text-[8px] font-black uppercase bg-green-500/20 text-green-400 border border-green-500/30 flex items-center gap-1">
                                            <div className="w-1.5 h-1.5 rounded-full bg-green-500 animate-pulse" /> Server :{selectedServer?.port}
                                        </span>
                                    )}
                                </h2>

                                {/* Group Voice Channel Selector */}
                                <div className="flex items-center gap-2 bg-black/40 border border-white/10 rounded-xl px-2.5 py-1 text-xs">
                                    <Volume2 size={13} className={selectedGroup.voice_channel ? 'text-indigo-400' : 'text-white/30'} />
                                    <span className="text-[10px] uppercase font-bold text-white/50 tracking-wider">Voice Room:</span>
                                    <select
                                        value={selectedGroup.voice_channel || ''}
                                        onChange={(e) => {
                                            const val = e.target.value || null
                                            updateGroup(selectedGroup.id, { voice_channel: val })
                                        }}
                                        className="bg-transparent text-[11px] font-bold text-white outline-none cursor-pointer hover:text-indigo-300 transition-colors"
                                    >
                                        <option value="" className="bg-[#121212] text-white/50">None (Unassigned)</option>
                                        {VOICE_ROOMS.map(room => (
                                            <option key={room} value={room} className="bg-[#121212] text-white">
                                                {room}
                                            </option>
                                        ))}
                                    </select>
                                    {(() => {
                                        const targetRoom = selectedGroup.voice_channel || 'Lobby'
                                        const isInThisRoom = Boolean(adminComms?.connected && adminComms.channel === targetRoom)
                                        const isConnectedElsewhere = Boolean(adminComms?.connected && !isInThisRoom)
                                        return (
                                            <button
                                                type="button"
                                                disabled={commsActionBusy}
                                                onClick={async () => {
                                                    setCommsActionBusy(true)
                                                    setGroupCommsNotice(null)
                                                    try {
                                                        if (isInThisRoom) {
                                                            await fetch('/api/mumble/admin/leave', { method: 'POST' })
                                                        } else {
                                                            const res = await fetch('/api/mumble/admin/join', {
                                                                method: 'POST',
                                                                headers: { 'Content-Type': 'application/json' },
                                                                body: JSON.stringify({ channel: targetRoom }),
                                                            })
                                                            const data = await res.json().catch(() => ({}))
                                                            if (data?.status === 'not_installed' || data?.status === 'server_offline' || data?.status === 'error') {
                                                                setGroupCommsNotice({
                                                                    text: data.message || 'Unable to join voice comms.',
                                                                    mumbleUrl: data.mumble_url || adminComms?.mumble_url,
                                                                    downloadUrl: data.download_url || adminComms?.download_url,
                                                                })
                                                            }
                                                        }
                                                        refreshLiveStream()
                                                    } catch {
                                                        setGroupCommsNotice({ text: 'Could not reach the voice service.' })
                                                    } finally {
                                                        setCommsActionBusy(false)
                                                    }
                                                }}
                                                className={`ml-1 inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] font-black uppercase tracking-wider border transition-colors whitespace-nowrap shrink-0 ${
                                                    isInThisRoom
                                                        ? 'bg-emerald-500/20 border-emerald-500/40 text-emerald-300 hover:bg-red-500/20 hover:border-red-500/40 hover:text-red-300'
                                                        : 'bg-indigo-500/15 border-indigo-500/35 text-indigo-300 hover:bg-indigo-500/30 hover:text-white'
                                                }`}
                                                title={
                                                    isInThisRoom
                                                        ? 'Click to leave voice comms'
                                                        : isConnectedElsewhere
                                                        ? `Switch Admin Comms to ${targetRoom}`
                                                        : `Join Admin Comms in ${targetRoom}`
                                                }
                                            >
                                                {isInThisRoom ? (
                                                    <>
                                                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                                                        On Comms
                                                        <PhoneOff size={10} />
                                                    </>
                                                ) : (
                                                    <>
                                                        <Headphones size={10} />
                                                        {isConnectedElsewhere ? 'Switch Here' : 'Join Comms'}
                                                    </>
                                                )}
                                            </button>
                                        )
                                    })()}
                                </div>
                                {groupCommsNotice && (
                                    <div className="w-full flex flex-wrap items-center gap-2 rounded-xl bg-amber-500/10 border border-amber-500/25 px-3 py-1.5 text-[11px] text-amber-100">
                                        <span>{groupCommsNotice.text}</span>
                                        {groupCommsNotice.mumbleUrl && (
                                            <a
                                                href={groupCommsNotice.mumbleUrl}
                                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-indigo-600/80 hover:bg-indigo-500 text-white text-[10px] font-bold"
                                            >
                                                <ExternalLink size={10} />
                                                Open Mumble Link
                                            </a>
                                        )}
                                        {groupCommsNotice.downloadUrl && (
                                            <a
                                                href={groupCommsNotice.downloadUrl}
                                                target="_blank"
                                                rel="noreferrer"
                                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-white/10 hover:bg-white/20 text-white/90 text-[10px] font-bold"
                                            >
                                                <ExternalLink size={10} />
                                                Download Mumble
                                            </a>
                                        )}
                                        <button
                                            type="button"
                                            onClick={() => setGroupCommsNotice(null)}
                                            className="ml-auto text-amber-200/70 hover:text-white"
                                            title="Dismiss"
                                        >
                                            <X size={12} />
                                        </button>
                                    </div>
                                )}
                            </div>
                            <div className="flex items-center gap-2 flex-wrap shrink-0">
                                {/* Check-In QR Button for Group */}
                                {(() => {
                                    const anyShowingFromRigs = selectedGroup.rig_ids.some(rid => {
                                        const r = rigs.find(x => x.rig_id === rid) as any
                                        return Boolean(r?.show_qr)
                                    })
                                    const isQrShowing =
                                        groupQrShowingMap[selectedGroup.id] !== undefined
                                            ? groupQrShowingMap[selectedGroup.id]
                                            : anyShowingFromRigs

                                    return (
                                        <button
                                            onClick={async () => {
                                                if (selectedGroup.rig_ids.length === 0) {
                                                    alert('Add rigs to this group first to generate Check-In QR codes.')
                                                    return
                                                }
                                                if (isQrShowing) {
                                                    setGroupQrShowingMap(prev => ({ ...prev, [selectedGroup.id]: false }))
                                                    await Promise.all(
                                                        selectedGroup.rig_ids.map(rid =>
                                                            fetch('/api/ridge/qr/visibility', {
                                                                method: 'POST',
                                                                headers: { 'Content-Type': 'application/json' },
                                                                body: JSON.stringify({ rig_id: rid, show_qr: false }),
                                                            })
                                                        )
                                                    )
                                                } else {
                                                    setGroupQrShowingMap(prev => ({ ...prev, [selectedGroup.id]: true }))
                                                    await fetch('/api/ridge/session/start', {
                                                        method: 'POST',
                                                        headers: { 'Content-Type': 'application/json' },
                                                        body: JSON.stringify({
                                                            rig_ids: selectedGroup.rig_ids,
                                                            group_id: selectedGroup.id,
                                                            group_name: selectedGroup.name,
                                                            track: selectedGroup.track,
                                                            track_layout: selectedGroup.track_layout,
                                                            show_qr_on_rigs: true,
                                                        }),
                                                    })
                                                }
                                                fetchGroups()
                                            }}
                                            className={`px-3.5 py-2 rounded-xl transition-all flex items-center gap-1.5 text-xs font-black uppercase border whitespace-nowrap shrink-0 ${
                                                isQrShowing
                                                    ? 'bg-emerald-500/20 hover:bg-emerald-500/30 border-emerald-500/40 text-emerald-300 shadow-lg shadow-emerald-500/10'
                                                    : 'bg-indigo-500/15 hover:bg-indigo-500/25 border-indigo-500/30 text-indigo-300'
                                            }`}
                                            title={
                                                isQrShowing
                                                    ? 'QR codes are currently displayed on group rigs — click to hide'
                                                    : 'Generate & display Check-In QR codes on this group’s rigs'
                                            }
                                        >
                                            <QrCode size={14} className={isQrShowing ? 'animate-pulse' : ''} />
                                            {isQrShowing ? 'Hide QR Codes' : 'Show QR Codes'}
                                        </button>
                                    )
                                })()}

                                {/* Single START RACE button — auto-deploys server for multiplayer */}
                                <button
                                    onClick={async () => {
                                        // Validate that all assigned rigs have a car selected
                                        const unassigned = selectedGroup.rig_ids.filter(rigId => {
                                            const c = getRigCar(rigId)
                                            return !c || c === '' || c === 'None'
                                        })
                                        if (unassigned.length > 0) {
                                            setUnassignedRigErrors(unassigned)
                                            return
                                        }
                                        setUnassignedRigErrors([])
                                        setGroupQrShowingMap(prev => ({ ...prev, [selectedGroup.id]: false }))

                                        // Ensure rigs in the group are synced to the group voice channel if set
                                        if (selectedGroup.voice_channel) {
                                            for (const rId of selectedGroup.rig_ids) {
                                                setRigVoice(rId, selectedGroup.voice_channel)
                                            }
                                        }

                                        // Flush any pending local rig car overrides so backend state matches UI
                                        await Promise.all(
                                            selectedGroup.rig_ids
                                                .filter(rId => rId in rigCarOverrides)
                                                .map(rId =>
                                                    fetch(`/api/rigs/${rId}/status`, {
                                                        method: 'POST',
                                                        headers: { 'Content-Type': 'application/json' },
                                                        body: JSON.stringify({ selected_car: rigCarOverrides[rId] || '' }),
                                                    }).catch(() => {})
                                                )
                                        )

                                        if (selectedGroup.mode !== 'solo') {
                                            const serverCars = selectedServer?.cars || []
                                            const missingCarOnServer = isSelectedServerRunning && selectedGroup.rig_ids.some(rId => {
                                                const car = getRigCar(rId)
                                                return Boolean(car && !serverCars.includes(car))
                                            })
                                            if (!isSelectedServerRunning || missingCarOnServer) {
                                                // Deploy (or restart with updated entry list) first — abort if it fails
                                                const ok = await startServerForGroup(selectedGroup.id)
                                                if (!ok) return
                                                // Let the server spin up before connecting clients
                                                await new Promise(r => setTimeout(r, 3000))
                                            }
                                        }
                                        sendGroupCommand(selectedGroup.id, 'LAUNCH_RACE')
                                    }}
                                    className="bg-ridge-brand/10 hover:bg-ridge-brand/20 text-ridge-brand px-4 py-2 rounded-xl transition-all flex items-center gap-2 text-xs font-black uppercase whitespace-nowrap shrink-0">
                                    <Play size={14} /> Start Race
                                </button>

                                {/* Single STOP button — kills race on all rigs + stops server */}
                                <button onClick={async () => {
                                    const killPromises: Promise<unknown>[] = [
                                        sendGroupCommand(selectedGroup.id, 'KILL_RACE'),
                                    ]
                                    if (selectedGroup.mode !== 'solo') {
                                        killPromises.push(stopServerForGroup(selectedGroup.id))
                                    }
                                    await Promise.all(killPromises)
                                    fetchGroups()
                                }}
                                    className="bg-red-500/10 hover:bg-red-500/20 text-red-400 px-4 py-2 rounded-xl transition-all flex items-center gap-2 text-xs font-black uppercase whitespace-nowrap shrink-0">
                                    <Power size={14} /> Stop
                                </button>
                                {selectedGroup.mode !== 'solo' && (
                                    <button onClick={async () => {
                                        try {
                                            const res = await fetch(`/api/server/preview-config/${selectedGroup.id}`)
                                            if (!res.ok) {
                                                const text = await res.text()
                                                alert(`Error fetching config: ${res.status}\n${text}`)
                                                return
                                            }
                                            const data = await res.json()
                                            if (data.status === 'success') {
                                                setPreviewTab('server_cfg')
                                                setPreviewConfig({
                                                    config: data.config || '',
                                                    extra_cfg: data.extra_cfg || '',
                                                    entry_list: data.entry_list || '',
                                                    csp_extra_options: data.csp_extra_options || '',
                                                })
                                            } else {
                                                alert(data.message)
                                            }
                                        } catch (e) { console.error(e) }
                                    }}
                                        className="bg-white/5 hover:bg-white/10 text-white/20 hover:text-white/60 px-3 py-2 rounded-xl transition-all flex items-center gap-1.5 text-xs font-black uppercase whitespace-nowrap shrink-0" title="Preview Server Config">
                                        <Server size={14} /> <span className="hidden sm:inline">Config</span>
                                    </button>
                                )}
                                {/* Spectate & Auto-Director controls — only shown for running servers */}
                                {selectedGroup.mode !== 'solo' && isSelectedServerRunning && (() => {
                                    const isSpectating = spectatorGroupId === selectedGroup.id
                                    return (
                                        <div className="flex items-center gap-1.5 shrink-0">
                                            <select
                                                value={directorMode}
                                                onChange={async e => {
                                                    const next = e.target.value as 'auto' | 'leader' | 'action' | 'manual'
                                                    setDirectorMode(next)
                                                    if (isSpectating) {
                                                        try {
                                                            await fetch(`/api/server/spectate/mode?director_mode=${encodeURIComponent(next)}&camera_mode=mix`, { method: 'POST' })
                                                        } catch { /* ignore */ }
                                                    }
                                                }}
                                                title="Spectator camera director mode"
                                                className="bg-white/5 border border-white/10 rounded-xl px-2.5 py-2 text-[10px] font-black uppercase tracking-wider text-white/70 outline-none focus:border-purple-400 cursor-pointer"
                                            >
                                                <option value="auto" className="bg-[#121212]">Auto Cam</option>
                                                <option value="leader" className="bg-[#121212]">Leader</option>
                                                <option value="action" className="bg-[#121212]">Action</option>
                                                <option value="manual" className="bg-[#121212]">Manual</option>
                                            </select>
                                            <button
                                                onClick={() => toggleSpectate(selectedGroup.id)}
                                                disabled={spectatorLoading}
                                                title={isSpectating ? 'Stop Spectating (Monitor 2)' : 'Watch on Monitor 2'}
                                                className={`px-3 py-2 rounded-xl transition-all flex items-center gap-1.5 text-xs font-black uppercase disabled:opacity-50 whitespace-nowrap shrink-0 ${
                                                    isSpectating
                                                        ? 'bg-purple-500/20 text-purple-400 border border-purple-500/30 hover:bg-purple-500/30'
                                                        : 'bg-white/5 hover:bg-purple-500/10 text-white/40 hover:text-purple-400 border border-transparent'
                                                }`}
                                            >
                                                <Eye size={14} />
                                                {isSpectating ? (
                                                    <span className="flex items-center gap-1">
                                                        <span className="w-1.5 h-1.5 rounded-full bg-purple-400 animate-pulse inline-block" />
                                                        Live
                                                    </span>
                                                ) : (
                                                    <span>Spectate</span>
                                                )}
                                            </button>
                                        </div>
                                    )
                                })()}
                                <button onClick={() => deleteGroup(selectedGroup.id)}
                                    className="bg-white/5 hover:bg-red-500/20 text-white/20 hover:text-red-400 p-2 rounded-xl transition-all shrink-0">
                                    <Trash2 size={14} />
                                </button>
                            </div>
                        </div>

                        {/* ---- Rig Assignment Row ---- */}
                        <div className="glass rounded-2xl p-5 border border-white/10 relative z-30">
                            <div className="flex items-center justify-between mb-3">
                                <h3 className="text-[9px] font-black uppercase tracking-widest text-white/50 flex items-center gap-1.5">
                                    <Users size={10} /> Assigned Rigs ({selectedGroup.rig_ids.length})
                                </h3>
                                {filterPreset && (
                                    <span className="text-[10px] font-bold text-ridge-brand bg-ridge-brand/10 border border-ridge-brand/30 px-2 py-0.5 rounded-md flex items-center gap-1">
                                        <Zap size={10} /> Preset Active: {carPresets.find(p => p.id === filterPreset)?.name}
                                    </span>
                                )}
                            </div>

                            {/* Validation warning banner if any rigs have no car selected */}
                            {unassignedRigErrors.length > 0 && (
                                <div className="mb-4 px-3.5 py-2.5 bg-red-500/15 border border-red-500/50 rounded-xl text-red-200 text-xs font-semibold flex items-center gap-2 animate-pulse">
                                    <AlertTriangle size={15} className="text-red-400 shrink-0" />
                                    <span>
                                        Please select a car for highlighted rigs ({unassignedRigErrors.join(', ')}) before starting the race.
                                    </span>
                                </div>
                            )}

                            {/* Car Preset Category Filter Dropdown */}
                            <div className="mb-4 bg-black/20 p-3 rounded-xl border border-white/5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
                                <div className="w-full sm:max-w-xs">
                                    <label className="flex items-center gap-1 text-[8px] uppercase font-black text-white/40 tracking-widest mb-1">
                                        <Car size={9} /> Car Preset
                                    </label>
                                    <Select
                                        value={filterPreset}
                                        onChange={e => {
                                            const val = e.target.value
                                            setFilterPreset(val)
                                            if (val) {
                                                const p = carPresets.find(x => x.id === val)
                                                if (p && p.car_ids.length > 0) {
                                                    updateGroup(selectedGroup.id, { car_pool: p.car_ids })
                                                }
                                            } else {
                                                updateGroup(selectedGroup.id, { car_pool: [] })
                                            }
                                        }}
                                    >
                                        {carPresets.length === 0 ? (
                                            <option value="" disabled>No presets created (create in /cars)</option>
                                        ) : (
                                            <>
                                                <option value="">All Fleet Cars</option>
                                                {carPresets.map(p => (
                                                    <option key={p.id} value={p.id}>
                                                        {p.name} ({p.car_ids.length} cars)
                                                    </option>
                                                ))}
                                            </>
                                        )}
                                    </Select>
                                    {selectedGroup.mode !== 'nohesi' && (
                                        <p className="text-[9px] text-white/35 mt-1">
                                            AI bots use cars from this preset
                                        </p>
                                    )}
                                </div>
                            </div>

                            <div className="flex flex-wrap gap-2">
                                {selectedGroup.rig_ids.map(rigId => {
                                    const rig = rigs.find(r => r.rig_id === rigId)
                                    const currentCar = getRigCar(rigId)
                                    const hasCarError = unassignedRigErrors.includes(rigId)
                                    const isPickerOpen = openPickerRigId === rigId

                                    const seen = new Set<string>()
                                    const activePresetObj = carPresets.find(x => x.id === filterPreset)
                                    let enabledCars: CatalogCar[] = activePresetObj
                                        ? cars.filter(c => activePresetObj.car_ids.includes(c.id))
                                        : (activeCarPool.length > 0
                                            ? cars.filter(c => activeCarPool.includes(c.id))
                                            : cars)

                                    // Ensure rig's current car is in the list
                                    if (currentCar && currentCar !== 'None' && !enabledCars.some(c => c.id === currentCar)) {
                                        const currentCarObj = cars.find(c => c.id === currentCar) || { id: currentCar, name: currentCar, brand: '', car_class: '' }
                                        enabledCars = [currentCarObj as any, ...enabledCars]
                                    }

                                    const filteredList = enabledCars
                                        .filter(c => { if (seen.has(c.id)) return false; seen.add(c.id); return true })
                                        .sort((a, b) => displayName(a.id).localeCompare(displayName(b.id)))

                                    return (
                                        <div
                                            key={rigId}
                                            className={`rounded-xl px-3 py-2.5 flex items-center gap-3 group transition-all relative ${
                                                isPickerOpen ? 'z-40' : 'z-10'
                                            } ${
                                                hasCarError
                                                    ? 'bg-red-500/10 border-2 border-red-500 shadow-[0_0_15px_rgba(239,68,68,0.3)]'
                                                    : 'bg-black/30 border border-white/5 hover:border-white/15'
                                            }`}
                                        >
                                            <div className={`w-2 h-2 rounded-full ${
                                                rig?.status === 'racing' ? 'bg-ridge-brand animate-pulse' :
                                                rig?.status === 'ready' ? 'bg-green-500' :
                                                rig?.status === 'setup' ? 'bg-blue-500 animate-pulse' :
                                                rig ? 'bg-white/20' : 'bg-red-500'
                                            }`} />
                                            <span className={`font-black italic text-xs ${hasCarError ? 'text-red-300' : 'text-white'}`}>{rigId}</span>
                                            {rig?.driver_name && (
                                                <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 border border-emerald-500/40 text-emerald-300 text-[9px] font-bold truncate max-w-28" title={`Checked in: ${rig.driver_name}`}>
                                                    {rig.driver_name}
                                                </span>
                                            )}

                                            {/* Per-rig searchable car picker */}
                                            <RigCarSearchPicker
                                                rigId={rigId}
                                                selectedCar={currentCar}
                                                availableCars={filteredList}
                                                onSelectCar={carId => setRigCar(rigId, carId)}
                                                hasError={hasCarError}
                                                isOpen={isPickerOpen}
                                                onToggleOpen={() => setOpenPickerRigId(prev => prev === rigId ? null : rigId)}
                                                onClose={() => setOpenPickerRigId(null)}
                                            />

                                            <button
                                                onClick={() => {
                                                    if (!currentCar || currentCar === 'None') {
                                                        setUnassignedRigErrors(prev => Array.from(new Set([...prev, rigId])))
                                                        return
                                                    }
                                                    if (
                                                        isSelectedServerRunning &&
                                                        selectedServer &&
                                                        selectedServer.cars.length > 0 &&
                                                        !selectedServer.cars.includes(currentCar)
                                                    ) {
                                                        const allowed = selectedServer.cars.slice(0, 6).map(displayName).join(', ')
                                                        setLiveActionNotice(
                                                            `${displayName(currentCar)} isn't loaded on the running server. Pick a loaded car (${allowed}${selectedServer.cars.length > 6 ? '...' : ''}) or restart via Start Race.`
                                                        )
                                                        setTimeout(() => setLiveActionNotice(null), 7000)
                                                        return
                                                    }
                                                    sendRigCommand(selectedGroup.id, rigId, 'LAUNCH_RACE')
                                                    if (isSelectedServerRunning) {
                                                        setLiveActionNotice(`Joining ${rigId} into live session...`)
                                                        setTimeout(() => setLiveActionNotice(null), 4000)
                                                    }
                                                }}
                                                className={
                                                    isSelectedServerRunning && rig?.status !== 'racing'
                                                        ? 'px-2 py-1 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 text-emerald-300 text-[9px] font-black uppercase tracking-wider flex items-center gap-1 transition-all shrink-0'
                                                        : 'text-white/25 hover:text-green-400 transition-colors shrink-0 mr-0.5'
                                                }
                                                title={isSelectedServerRunning ? "Join live session" : (selectedGroup.mode !== 'solo' ? "Join Race" : "Start Race")}
                                            >
                                                <Play size={10} />
                                                {isSelectedServerRunning && rig?.status !== 'racing' && <span>Join</span>}
                                            </button>
                                            <button
                                                onClick={async () => {
                                                    await sendRigCommand(selectedGroup.id, rigId, 'KILL_RACE')
                                                    setUnassignedRigErrors(prev => prev.filter(id => id !== rigId))
                                                    removeRigFromGroup(selectedGroup.id, rigId)
                                                }}
                                                className="text-white/30 hover:text-red-400 transition-colors shrink-0"
                                                title="Remove rig from session"
                                            >
                                                <UserMinus size={12} />
                                            </button>
                                        </div>
                                    )
                                })}

                                {/* Add / move rig dropdown */}
                                {rigs.filter(r => !selectedGroup.rig_ids.includes(r.rig_id)).length > 0 && (
                                    <div className="relative">
                                        <select
                                            className="bg-white/5 border border-dashed border-white/10 rounded-xl px-3 py-2.5 text-[10px] font-bold outline-none cursor-pointer hover:border-ridge-brand/40 transition-all appearance-none pr-7"
                                            value=""
                                            onChange={e => { if (e.target.value) { addRigToGroup(selectedGroup.id, e.target.value) } }}
                                        >
                                            <option value="" disabled>+ Add / move rig...</option>
                                            {rigs.filter(r => !selectedGroup.rig_ids.includes(r.rig_id)).map(r => {
                                                const currentGroup = groups.find(g => g.rig_ids.includes(r.rig_id))
                                                return (
                                                    <option key={r.rig_id} value={r.rig_id}>
                                                        {r.rig_id}{currentGroup ? ` (in ${currentGroup.name})` : ''}
                                                    </option>
                                                )
                                            })}
                                        </select>
                                        <ChevronDown size={10} className="absolute right-2 top-1/2 -translate-y-1/2 text-white/30 pointer-events-none" />
                                    </div>
                                )}

                                {selectedGroup.rig_ids.length === 0 && rigs.length === 0 && (
                                    <div className="text-[10px] text-white/30 font-bold uppercase py-2">No rigs available</div>
                                )}
                            </div>
                        </div>

                        {/* ---- ENVIRONMENT ---- */}
                        <div className="glass rounded-2xl p-5 border border-white/10 space-y-3 relative z-10">
                            <h4 className="text-[9px] uppercase font-black text-white/50 tracking-[0.3em] mb-1">Environment</h4>

                            {/* Track + Weather + Time dropdowns row */}
                            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                                <div className="min-w-0">
                                    {(() => {
                                        const isNoHesi = selectedGroup.mode === 'nohesi'
                                        const categoryIds = isNoHesi ? mapCategories.nohesi : mapCategories.racing
                                        const hasCategoryMaps = categoryIds.length > 0
                                        const filteredByCategory = hasCategoryMaps && !showAllMaps
                                            ? tracks.filter(t => categoryIds.includes(t.id) || t.id === selectedGroup.track)
                                            : (activeMapPool.length > 0
                                                ? tracks.filter(t => activeMapPool.includes(t.id) || t.id === selectedGroup.track)
                                                : tracks)
                                        return (
                                            <>
                                                <div className="flex items-center justify-between gap-2 mb-1">
                                                    <label className="flex items-center gap-1 text-[9px] uppercase font-black text-white/50 tracking-widest">
                                                        <Map size={9} /> Circuit
                                                        <span className={`ml-1 px-1.5 py-0.2 rounded text-[7px] font-black uppercase ${isNoHesi ? 'bg-purple-500/20 text-purple-300' : 'bg-blue-500/20 text-blue-300'}`}>
                                                            {isNoHesi ? 'No Hesi' : 'Racing'}
                                                        </span>
                                                    </label>
                                                    {hasCategoryMaps ? (
                                                        <button
                                                            type="button"
                                                            onClick={() => setShowAllMaps(prev => !prev)}
                                                            className="text-[9px] font-bold uppercase tracking-wider text-white/40 hover:text-white transition-colors"
                                                        >
                                                            {showAllMaps ? 'Section Only' : 'All Maps'}
                                                        </button>
                                                    ) : onNavigateMaps ? (
                                                        <button
                                                            type="button"
                                                            onClick={onNavigateMaps}
                                                            className="text-[9px] font-bold uppercase tracking-wider text-indigo-300/75 hover:text-indigo-200 transition-colors"
                                                        >
                                                            Sort Maps
                                                        </button>
                                                    ) : null}
                                                </div>
                                                <div className="flex gap-2">
                                                    <div className="flex-1 min-w-0">
                                                        <Select value={selectedGroup.track} onChange={e => {
                                                            const trackId = e.target.value
                                                            const t = tracks.find(x => x.id === trackId)
                                                            const preferredLayout = t?.layouts && t.layouts.length > 0
                                                                ? (t.layouts.find(l => l.has_ai_spline !== false) ?? t.layouts[0]).id
                                                                : ""
                                                            updateGroup(selectedGroup.id, { 
                                                                track: trackId, 
                                                                track_layout: preferredLayout,
                                                            })
                                                        }}>
                                                            {filteredByCategory.map(t => <option key={t.id} value={t.id}>{displayName(t.id)}</option>)}
                                                        </Select>
                                                    </div>
                                                    {(() => {
                                                        const t = tracks.find(x => x.id === selectedGroup.track)
                                                        if (t && t.layouts && t.layouts.length > 0) {
                                                            return (
                                                                <div className="flex-1 min-w-0">
                                                                    <Select value={selectedGroup.track_layout || ''} onChange={e => updateGroup(selectedGroup.id, { track_layout: e.target.value })}>
                                                                        {t.layouts.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
                                                                    </Select>
                                                                </div>
                                                            )
                                                        }
                                                        return null
                                                    })()}
                                                </div>
                                            </>
                                        )
                                    })()}
                                    
                                    {/* Track Map Image */}
                                    <div className="mt-2.5 h-28 bg-black/40 rounded-lg border border-white/5 overflow-hidden relative flex items-center justify-center">
                                        <img 
                                            src={`/api/tracks/${selectedGroup.track}${selectedGroup.track_layout ? '/' + selectedGroup.track_layout : ''}/map`} 
                                            alt="Track Map"
                                            className="w-full h-full object-contain p-2"
                                            onError={(e) => {
                                                (e.target as HTMLImageElement).style.display = 'none';
                                            }}
                                        />
                                    </div>
                                </div>
                                <div className="min-w-0">
                                    <label className="flex items-center gap-1 text-[9px] uppercase font-black text-white/50 tracking-widest mb-1"><Cloud size={9} /> Weather</label>
                                    <Select value={normalizeWeatherId(selectedGroup.weather)} onChange={e => updateGroup(selectedGroup.id, { weather: e.target.value })}>
                                        {weather.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
                                    </Select>
                                </div>
                                <div className="min-w-0">
                                    <label className="flex items-center gap-1 text-[9px] uppercase font-black text-white/50 tracking-widest mb-1"><Sun size={9} /> Time of Day</label>
                                    {(() => {
                                        const availableSteps = TIME_STEPS
                                        const currentIdx = (() => {
                                            let best = 0
                                            let minDiff = 999
                                            availableSteps.forEach((s, idx) => {
                                                const diff = Math.abs(s.angle - selectedGroup.sun_angle)
                                                if (diff < minDiff) { minDiff = diff; best = idx }
                                            })
                                            return best
                                        })()
                                        return (
                                            <Select value={currentIdx.toString()}
                                                onChange={e => updateGroup(selectedGroup.id, { sun_angle: availableSteps[parseInt(e.target.value)].angle })}>
                                                {availableSteps.map((s, idx) => (
                                                    <option key={idx} value={idx}>{s.label}</option>
                                                ))}
                                            </Select>
                                        )
                                    })()}
                                </div>
                            </div>

                            {/* Time Speed */}
                            <SliderRow label="Time Mult." icon={Clock} value={selectedGroup.time_mult ?? 1} min={1} max={100} unit="x"
                                onChange={v => updateGroup(selectedGroup.id, { time_mult: v })} />

                            {/* Temperature */}
                            <SliderRow label="Temp" icon={Sun} value={selectedGroup.ambient_temp ?? 26} min={5} max={45} unit="°C"
                                onChange={v => updateGroup(selectedGroup.id, { ambient_temp: v })} />

                            {/* Track Grip */}
                            <SliderRow label="Grip" icon={Gauge} value={selectedGroup.track_grip ?? 100} min={50} max={100} unit="%"
                                onChange={v => updateGroup(selectedGroup.id, { track_grip: v })} />

                            {/* WeatherFX & Rain Physics */}
                            <div className="pt-3 border-t border-white/5 space-y-3">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="flex items-center gap-1.5 text-[9px] uppercase font-black text-white/50 tracking-widest">
                                        <Droplets size={11} className="text-sky-400" /> WeatherFX &amp; Rain
                                    </span>
                                    <div className="flex flex-wrap items-center gap-2">
                                        <button
                                            type="button"
                                            onClick={() => updateGroup(selectedGroup.id, { weather_fx_enabled: !(selectedGroup.weather_fx_enabled ?? true) })}
                                            className={`px-2.5 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap shrink-0 transition-all ${(selectedGroup.weather_fx_enabled ?? true)
                                                ? 'bg-sky-500/20 text-sky-400 border border-sky-500/40'
                                                : 'bg-white/5 text-white/40 border border-white/10'
                                                }`}
                                        >
                                            WeatherFX {(selectedGroup.weather_fx_enabled ?? true) ? 'ON' : 'OFF'}
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() => updateGroup(selectedGroup.id, { dynamic_weather: !(selectedGroup.dynamic_weather ?? false) })}
                                            className={`px-2.5 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap shrink-0 transition-all ${selectedGroup.dynamic_weather
                                                ? 'bg-purple-500/20 text-purple-300 border border-purple-500/40'
                                                : 'bg-white/5 text-white/40 border border-white/10'
                                                }`}
                                        >
                                            Dynamic {selectedGroup.dynamic_weather ? 'ON' : 'OFF'}
                                        </button>
                                        {isSelectedServerRunning && (
                                            <button
                                                type="button"
                                                onClick={() => pushLiveWeather(selectedGroup.id, selectedGroup.weather, selectedGroup.weather_transition_sec ?? 0)}
                                                className="px-2.5 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap shrink-0 bg-ridge-brand/20 text-ridge-brand border border-ridge-brand/40 hover:bg-ridge-brand/30 transition-all"
                                            >
                                                Push Weather Live
                                            </button>
                                        )}
                                    </div>
                                </div>

                                {(selectedGroup.weather_fx_enabled ?? true) && (
                                    <SliderRow
                                        label="Rain Grip Loss"
                                        icon={Droplets}
                                        value={Math.round((selectedGroup.rain_grip_reduction ?? 0.15) * 100)}
                                        min={0}
                                        max={50}
                                        unit="%"
                                        onChange={v => updateGroup(selectedGroup.id, { rain_grip_reduction: v / 100 })}
                                    />
                                )}

                                {isSelectedServerRunning && (
                                    <div className="flex items-center gap-2 pt-1">
                                        <MessageSquare size={12} className="text-white/40 shrink-0" />
                                        <input
                                            type="text"
                                            value={adminBroadcast}
                                            onChange={e => setAdminBroadcast(e.target.value)}
                                            onKeyDown={e => { if (e.key === 'Enter') sendAdminBroadcast(selectedGroup.id) }}
                                            placeholder="Broadcast message to drivers on this server..."
                                            className="flex-1 min-w-0 bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-xs outline-none focus:border-ridge-brand"
                                        />
                                        <button
                                            type="button"
                                            onClick={() => sendAdminBroadcast(selectedGroup.id)}
                                            className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-ridge-brand/30 text-white/80 hover:text-white text-[10px] font-black uppercase tracking-wider flex items-center gap-1 whitespace-nowrap shrink-0 transition-all"
                                        >
                                            <Send size={10} /> Send
                                        </button>
                                    </div>
                                )}

                                {liveActionNotice && (
                                    <div className="text-[10px] font-bold text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-lg px-2.5 py-1.5">
                                        {liveActionNotice}
                                    </div>
                                )}
                            </div>
                        </div>

                        {/* ---- RACE SETTINGS ---- */}
                        <div className="glass rounded-2xl p-5 border border-white/10 space-y-3">
                            <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
                                <h4 className="text-[9px] uppercase font-black text-white/50 tracking-[0.3em]">Race Settings</h4>
                                <div className="flex flex-wrap items-center gap-1.5">
                                    <button
                                        onClick={() => updateGroup(selectedGroup.id, { allow_wrong_way: !selectedGroup.allow_wrong_way })}
                                        className={`flex items-center gap-1.5 px-3 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap border transition-all ${selectedGroup.allow_wrong_way
                                                ? 'bg-amber-500/20 text-amber-400 border-amber-500/50 shadow-lg shadow-amber-500/10'
                                                : 'bg-white/5 text-white/40 border-white/10 hover:border-white/20'
                                            }`}
                                    >
                                        <RefreshCw size={10} /> {selectedGroup.allow_wrong_way ? 'Wrong Way OK' : 'Wrong Way OFF'}
                                    </button>
                                    <button
                                        onClick={() => updateGroup(selectedGroup.id, { unlimited_fuel: !selectedGroup.unlimited_fuel })}
                                        className={`flex items-center gap-1.5 px-3 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap border transition-all ${selectedGroup.unlimited_fuel
                                                ? 'bg-green-500/20 text-green-400 border-green-500/50 shadow-lg shadow-green-500/10'
                                                : 'bg-white/5 text-white/40 border-white/10 hover:border-white/20'
                                            }`}
                                    >
                                        <Settings size={10} /> {selectedGroup.unlimited_fuel ? 'Fuel: UNLIMITED' : 'Fuel: NORMAL'}
                                    </button>
                                    <button
                                        onClick={() => updateGroup(selectedGroup.id, { damage_enabled: !selectedGroup.damage_enabled })}
                                        className={`flex items-center gap-1.5 px-3 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap border transition-all ${selectedGroup.damage_enabled
                                                ? 'bg-white/5 text-white/40 border-white/10 hover:border-white/20'
                                                : 'bg-blue-500/20 text-blue-400 border-blue-500/50 shadow-lg shadow-blue-500/10'
                                            }`}
                                    >
                                        <Settings size={10} /> {selectedGroup.damage_enabled ? 'Damage: ON' : 'Damage: OFF'}
                                    </button>
                                    <button
                                        onClick={() => updateGroup(selectedGroup.id, { penalties_enabled: !selectedGroup.penalties_enabled })}
                                        className={`flex items-center gap-1.5 px-3 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap border transition-all ${selectedGroup.penalties_enabled
                                                ? 'bg-red-500/20 text-red-400 border-red-500/50 shadow-lg shadow-red-500/10'
                                                : 'bg-white/5 text-white/40 border-white/10 hover:border-white/20'
                                            }`}
                                    >
                                        <Settings size={10} /> {selectedGroup.penalties_enabled ? 'Penalties: ON' : 'Penalties: OFF'}
                                    </button>
                                </div>
                            </div>

                            {/* Session Timing: Freeplay + Session Timer */}
                            <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3 space-y-2.5">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <label className="flex items-center gap-1.5 text-[9px] uppercase font-black text-white/55 tracking-widest">
                                        <Clock size={10} /> Session Timing
                                    </label>
                                    <button
                                        type="button"
                                        onClick={() => updateGroup(selectedGroup.id, { freeplay: !selectedGroup.freeplay })}
                                        className={`flex items-center gap-1.5 px-3 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap border transition-all ${selectedGroup.freeplay
                                                ? 'bg-amber-500/20 text-amber-300 border-amber-500/50 shadow-lg shadow-amber-500/10'
                                                : 'bg-white/5 text-white/50 border-white/10 hover:border-white/25 hover:text-white'
                                            }`}
                                    >
                                        <Zap size={10} /> {selectedGroup.freeplay ? '∞ Freeplay ON' : 'Freeplay'}
                                    </button>
                                </div>
                                {!selectedGroup.freeplay ? (
                                    <div className="flex flex-wrap items-center gap-3">
                                        <SmartNumberInput min={1} max={480} value={selectedGroup.session_duration_min ?? 30} placeholder="30"
                                            onChange={(val: number) => updateGroup(selectedGroup.id, { session_duration_min: val || 30 })}
                                            className="w-20 bg-black/40 border border-white/10 rounded-lg px-2.5 py-1 text-xs font-bold outline-none focus:border-ridge-brand text-center" />
                                        <span className="text-[10px] text-white/40 font-bold uppercase">minutes per session</span>
                                        <div className="flex items-center gap-1.5 ml-auto">
                                            <button type="button" onClick={() => updateGroup(selectedGroup.id, { session_duration_min: (selectedGroup.session_duration_min || 30) + 5 })}
                                                className="bg-white/5 hover:bg-ridge-brand/20 hover:text-ridge-brand text-[10px] font-black uppercase text-white/50 px-2 py-1 rounded transition-colors">
                                                +5m
                                            </button>
                                            <button type="button" onClick={() => updateGroup(selectedGroup.id, { session_duration_min: (selectedGroup.session_duration_min || 30) + 15 })}
                                                className="bg-white/5 hover:bg-ridge-brand/20 hover:text-ridge-brand text-[10px] font-black uppercase text-white/50 px-2 py-1 rounded transition-colors">
                                                +15m
                                            </button>
                                        </div>
                                    </div>
                                ) : (
                                    <p className="text-[10px] text-amber-300/80 font-bold uppercase tracking-widest">
                                        Freeplay active — 2-hour open practice (runs until stopped)
                                    </p>
                                )}
                            </div>

                            <div
                                aria-disabled={Boolean(selectedGroup.freeplay)}
                                className={`grid grid-cols-1 sm:grid-cols-3 gap-3 transition-all ${selectedGroup.freeplay ? 'opacity-35 grayscale-[45%] pointer-events-none select-none' : ''}`}
                            >
                                {/* Practice Card */}
                                <div className={`flex flex-col p-3 rounded-xl border transition-colors ${selectedGroup.practice_enabled ? 'border-ridge-brand bg-ridge-brand/5' : 'border-white/10 bg-white/5 opacity-50'}`}>
                                    <label className="flex items-center gap-2 cursor-pointer mb-2">
                                        <input type="checkbox" className="accent-ridge-brand w-3.5 h-3.5" checked={selectedGroup.practice_enabled ?? false}
                                            onChange={e => updateGroup(selectedGroup.id, { practice_enabled: e.target.checked })} />
                                        <span className="text-[10px] uppercase font-black text-white/70 tracking-widest flex items-center gap-1"><Timer size={10}/> Practice</span>
                                    </label>
                                    {selectedGroup.practice_enabled && (
                                        <div className="flex items-center gap-2 mt-auto">
                                            <SmartNumberInput min={1} max={120} value={selectedGroup.practice_time}
                                                onChange={(val: number) => updateGroup(selectedGroup.id, { practice_time: val })}
                                                className="w-16 bg-black/40 border border-white/10 rounded px-2 py-1 text-xs font-bold outline-none focus:border-ridge-brand text-center" />
                                            <span className="text-[9px] font-bold text-white/40 uppercase">Minutes</span>
                                        </div>
                                    )}
                                </div>
                                {/* Qualy Card */}
                                <div className={`flex flex-col p-3 rounded-xl border transition-colors ${selectedGroup.qualy_enabled ? 'border-ridge-brand bg-ridge-brand/5' : 'border-white/10 bg-white/5 opacity-50'}`}>
                                    <label className="flex items-center gap-2 cursor-pointer mb-2">
                                        <input type="checkbox" className="accent-ridge-brand w-3.5 h-3.5" checked={selectedGroup.qualy_enabled ?? false}
                                            onChange={e => updateGroup(selectedGroup.id, { qualy_enabled: e.target.checked })} />
                                        <span className="text-[10px] uppercase font-black text-white/70 tracking-widest flex items-center gap-1"><Trophy size={10}/> Qualify</span>
                                    </label>
                                    {selectedGroup.qualy_enabled && (
                                        <div className="flex items-center gap-2 mt-auto">
                                            <SmartNumberInput min={1} max={120} value={selectedGroup.qualy_time}
                                                onChange={(val: number) => updateGroup(selectedGroup.id, { qualy_time: val })}
                                                className="w-16 bg-black/40 border border-white/10 rounded px-2 py-1 text-xs font-bold outline-none focus:border-ridge-brand text-center" />
                                            <span className="text-[9px] font-bold text-white/40 uppercase">Minutes</span>
                                        </div>
                                    )}
                                </div>
                                {/* Race Card */}
                                <div className={`flex flex-col p-3 rounded-xl border transition-colors ${selectedGroup.race_enabled !== false ? 'border-ridge-brand bg-ridge-brand/5' : 'border-white/10 bg-white/5 opacity-50'}`}>
                                    <label className="flex items-center gap-2 cursor-pointer mb-2">
                                        <input type="checkbox" className="accent-ridge-brand w-3.5 h-3.5" checked={selectedGroup.race_enabled !== false}
                                            onChange={e => updateGroup(selectedGroup.id, { race_enabled: e.target.checked })} />
                                        <span className="text-[10px] uppercase font-black text-white/70 tracking-widest flex items-center gap-1"><Flag size={10}/> Race</span>
                                    </label>
                                    {selectedGroup.race_enabled !== false && (
                                        <div className="flex items-center gap-2 mt-auto">
                                            <SmartNumberInput min={1} max={200} value={selectedGroup.race_laps}
                                                onChange={(val: number) => updateGroup(selectedGroup.id, { race_laps: val })}
                                                className="w-16 bg-black/40 border border-white/10 rounded px-2 py-1 text-xs font-bold outline-none focus:border-ridge-brand text-center" />
                                            <span className="text-[9px] font-bold text-white/40 uppercase">Laps</span>
                                        </div>
                                    )}
                                </div>
                            </div>

                            {/* AI & No Hesi Traffic Controls (strictly split by session mode) */}
                            {(() => {
                                const isNoHesi = selectedGroup.mode === 'nohesi'
                                const aiUnavailable = trackAiStatus.supported === false
                                const currentAiMode: 'off' | 'race' = selectedGroup.ai_mode === 'race' ? 'race' : 'off'
                                const aiOverlay = aiUnavailable ? (
                                    <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 rounded-xl bg-black/60 backdrop-blur-[1px] border border-amber-500/40 px-4 py-3 text-center">
                                        <div className="flex items-center gap-1.5 text-[11px] font-black uppercase tracking-wider text-amber-300">
                                            <AlertTriangle size={14} className="shrink-0" />
                                            <span>{trackAiStatus.mismatchTrack ? 'Mismatched AI Spline File' : 'No AI Traffic / Spline File'}</span>
                                        </div>
                                        <p className="text-[10px] font-semibold text-white/80 max-w-md leading-snug">
                                            {trackAiStatus.mismatchTrack
                                                ? `AI spline is built for "${trackAiStatus.mismatchTrack}", not "${selectedGroup.track}".`
                                                : `No fast_lane.ai or fast_lane.aip spline found for this track/layout.`}
                                        </p>
                                        <div className="flex items-center gap-2 pt-0.5">
                                            {!isNoHesi && (
                                                <button
                                                    type="button"
                                                    onClick={() => updateGroup(selectedGroup.id, { ai_mode: 'off' })}
                                                    className="px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/45 text-[9px] font-black uppercase tracking-wider text-amber-200 transition-all"
                                                >
                                                    Switch to Off
                                                </button>
                                            )}
                                            <button
                                                type="button"
                                                onClick={() => setTrackAiRefreshNonce(n => n + 1)}
                                                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/15 border border-white/15 text-[9px] font-black uppercase tracking-wider text-white/75 transition-all"
                                            >
                                                <RefreshCw size={10} /> Re-check
                                            </button>
                                        </div>
                                    </div>
                                ) : null

                                if (!isNoHesi) {
                                    return (
                                        <div className="pt-3 border-t border-white/5 space-y-3 mt-3">
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <div className="flex flex-wrap items-center gap-2">
                                                    <label className="flex items-center gap-1.5 text-[9px] uppercase font-black text-white/50 tracking-widest">
                                                        <Cpu size={10} /> AI Race Bots
                                                    </label>
                                                    {aiUnavailable && (
                                                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-amber-500/15 border border-amber-500/35 text-[8px] font-black uppercase tracking-wider text-amber-300">
                                                            <AlertTriangle size={9} /> {trackAiStatus.mismatchTrack ? 'Spline Mismatch' : 'No AI Spline'}
                                                        </span>
                                                    )}
                                                </div>
                                                <div className="flex items-center gap-1 bg-white/5 p-0.5 rounded-lg border border-white/10">
                                                    {(['off', 'race'] as const).map(modeOpt => {
                                                        const active = currentAiMode === modeOpt
                                                        const label = modeOpt === 'off' ? 'Off' : 'AI Bots'
                                                        return (
                                                            <button
                                                                key={modeOpt}
                                                                type="button"
                                                                onClick={() => updateGroup(selectedGroup.id, { ai_mode: modeOpt })}
                                                                className={`px-3 py-1 rounded-md text-[9px] font-black uppercase tracking-wider transition-all ${active
                                                                    ? 'bg-ridge-brand text-white shadow'
                                                                    : 'text-white/40 hover:text-white/80'
                                                                    }`}
                                                            >
                                                                {label}
                                                            </button>
                                                        )
                                                    })}
                                                </div>
                                            </div>

                                            {currentAiMode === 'off' ? (
                                                <p className="text-[10px] text-white/35 font-bold uppercase tracking-widest">
                                                    Human drivers only
                                                </p>
                                            ) : (
                                                <div className={`relative rounded-xl ${aiUnavailable ? 'min-h-[116px]' : ''}`}>
                                                    <div
                                                        aria-disabled={aiUnavailable}
                                                        className={`space-y-2 transition-all ${aiUnavailable ? 'blur-[3px] opacity-35 pointer-events-none select-none' : ''}`}
                                                    >
                                                        <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                                                            <div className="sm:w-1/3">
                                                                <label className="flex items-center gap-1 text-[9px] uppercase font-black text-white/50 tracking-widest mb-1"><Cpu size={9} /> AI Cars</label>
                                                                <SmartNumberInput min={0} max={30} value={selectedGroup.ai_count}
                                                                    onChange={(val: number) => updateGroup(selectedGroup.id, { ai_count: val })}
                                                                    className="w-full bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-xs font-bold outline-none focus:border-ridge-brand" />
                                                            </div>
                                                            <div className={`flex-1 min-w-0 flex flex-col ${selectedGroup.ai_count === 0 ? 'opacity-30 pointer-events-none' : ''}`}>
                                                                <label className="flex items-center gap-1 text-[9px] uppercase font-black text-white/50 tracking-widest mb-1"><Gauge size={9} /> AI Skill</label>
                                                                <div className="flex items-center gap-3">
                                                                    <span className="text-[8px] text-white/25 font-mono w-4 shrink-0">0</span>
                                                                    <input type="range" min={0} max={5} step={1}
                                                                        value={AI_STEPS.findIndex(s => s.value === selectedGroup.ai_difficulty) >= 0 ? AI_STEPS.findIndex(s => s.value === selectedGroup.ai_difficulty) : 3}
                                                                        onChange={e => updateGroup(selectedGroup.id, { ai_difficulty: AI_STEPS[parseInt(e.target.value)].value })}
                                                                        className="flex-1 accent-ridge-brand cursor-pointer h-1"
                                                                        disabled={aiUnavailable || selectedGroup.ai_count === 0} />
                                                                    <span className="text-[8px] text-white/25 font-mono w-4 shrink-0">5</span>
                                                                    <span className="text-xs font-black w-24 text-right text-white/70">
                                                                        {selectedGroup.ai_count === 0 ? 'No AI' : `${AI_STEPS.find(s => s.value === selectedGroup.ai_difficulty)?.label ?? 'Medium'} (${selectedGroup.ai_difficulty})`}
                                                                    </span>
                                                                </div>
                                                            </div>
                                                        </div>
                                                    </div>
                                                    {aiOverlay}
                                                </div>
                                            )}
                                        </div>
                                    )
                                }

                                const effDensity = selectedGroup.traffic_density ?? 10
                                const effSpeed = selectedGroup.traffic_max_speed_kph ?? 100
                                const effAggr = Math.round((selectedGroup.traffic_aggression ?? 0.5) * 100)
                                const matchedTrafficPreset = NO_HESI_TRAFFIC_PRESETS.find(
                                    p =>
                                        p.density === effDensity &&
                                        p.pool === selectedGroup.ai_count &&
                                        p.maxSpeed === effSpeed &&
                                        Math.round(p.aggression * 100) === effAggr
                                )

                                return (
                                    <div className="pt-3 border-t border-white/5 space-y-3 mt-3">
                                        <div className="flex flex-wrap items-center justify-between gap-2">
                                            <div className="flex flex-wrap items-center gap-2">
                                                <label className="flex items-center gap-1.5 text-[9px] uppercase font-black text-purple-300 tracking-widest">
                                                    <Zap size={10} /> No Hesi Traffic
                                                </label>
                                                {aiUnavailable && (
                                                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-amber-500/15 border border-amber-500/35 text-[8px] font-black uppercase tracking-wider text-amber-300">
                                                        <AlertTriangle size={9} /> {trackAiStatus.mismatchTrack ? 'Spline Mismatch' : 'No AI Spline'}
                                                    </span>
                                                )}
                                            </div>
                                        </div>

                                        <div className={`relative rounded-xl ${aiUnavailable ? 'min-h-[116px]' : ''}`}>
                                            <div
                                                aria-disabled={aiUnavailable}
                                                className={`space-y-3 bg-white/[0.02] border border-white/10 rounded-xl p-3 transition-all ${aiUnavailable ? 'blur-[3px] opacity-35 pointer-events-none select-none' : ''}`}
                                            >
                                                <div className="space-y-1.5">
                                                    <div className="flex items-center justify-between gap-2">
                                                        <label className="text-[9px] uppercase font-black text-white/50 tracking-widest">Traffic Preset</label>
                                                        {!matchedTrafficPreset && (
                                                            <span className="px-2 py-0.5 rounded bg-white/5 border border-white/10 text-[8px] font-black uppercase tracking-wider text-white/45">
                                                                Custom
                                                            </span>
                                                        )}
                                                    </div>
                                                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                                                        {NO_HESI_TRAFFIC_PRESETS.map(preset => {
                                                            const isPresetActive = matchedTrafficPreset?.id === preset.id
                                                            return (
                                                                <button
                                                                    key={preset.id}
                                                                    type="button"
                                                                    disabled={aiUnavailable}
                                                                    onClick={() => updateGroup(selectedGroup.id, {
                                                                        traffic_density: preset.density,
                                                                        ai_count: preset.pool,
                                                                        traffic_max_speed_kph: preset.maxSpeed,
                                                                        traffic_aggression: preset.aggression,
                                                                    })}
                                                                    className={`flex flex-col items-start rounded-lg border px-2.5 py-1.5 text-left transition-all ${isPresetActive
                                                                        ? preset.activeClass
                                                                        : 'bg-white/5 border-white/10 text-white/60 hover:text-white/90 hover:border-white/20'
                                                                        }`}
                                                                >
                                                                    <span className="text-[10px] font-black uppercase tracking-wider">{preset.label}</span>
                                                                    <span className="text-[9px] font-mono opacity-75">{preset.subtitle}</span>
                                                                </button>
                                                            )
                                                        })}
                                                    </div>
                                                </div>

                                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                                                    <div>
                                                        <label className="text-[9px] uppercase font-black text-white/50 tracking-widest block mb-1">Traffic Density / Player</label>
                                                        <SmartNumberInput
                                                            min={1}
                                                            max={40}
                                                            value={selectedGroup.traffic_density ?? 10}
                                                            onChange={(val: number) => updateGroup(selectedGroup.id, { traffic_density: Math.max(1, val) })}
                                                            className="w-full bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-xs font-bold outline-none focus:border-ridge-brand"
                                                        />
                                                    </div>
                                                    <div>
                                                        <label className="text-[9px] uppercase font-black text-white/50 tracking-widest block mb-1">Total Traffic Pool</label>
                                                        <SmartNumberInput
                                                            min={0}
                                                            max={60}
                                                            value={selectedGroup.ai_count}
                                                            onChange={(val: number) => updateGroup(selectedGroup.id, { ai_count: Math.max(0, val) })}
                                                            className="w-full bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-xs font-bold outline-none focus:border-ridge-brand"
                                                        />
                                                    </div>
                                                    <div>
                                                        <label className="text-[9px] uppercase font-black text-white/50 tracking-widest block mb-1">Traffic Car Preset</label>
                                                        <Select
                                                            value={carPresets.find(p => JSON.stringify(p.car_ids) === JSON.stringify(selectedGroup.traffic_car_pool || []))?.id || ''}
                                                            onChange={e => {
                                                                const p = carPresets.find(x => x.id === e.target.value)
                                                                updateGroup(selectedGroup.id, { traffic_car_pool: p ? p.car_ids : [] })
                                                            }}
                                                        >
                                                            <option value="">Use Session Car Pool</option>
                                                            {carPresets.map(p => (
                                                                <option key={p.id} value={p.id}>{p.name} ({p.car_ids.length})</option>
                                                            ))}
                                                        </Select>
                                                    </div>
                                                </div>

                                                <SliderRow
                                                    label="Max Speed"
                                                    icon={Gauge}
                                                    value={selectedGroup.traffic_max_speed_kph ?? 100}
                                                    min={40}
                                                    max={220}
                                                    step={5}
                                                    unit=" km/h"
                                                    onChange={v => updateGroup(selectedGroup.id, { traffic_max_speed_kph: v })}
                                                />

                                                <div className="flex flex-wrap items-center gap-3">
                                                    <div className="min-w-[220px] flex-1">
                                                        <SliderRow
                                                            label="Aggression"
                                                            icon={Zap}
                                                            value={Math.round((selectedGroup.traffic_aggression ?? 0.5) * 100)}
                                                            min={0}
                                                            max={100}
                                                            step={5}
                                                            unit="%"
                                                            onChange={v => updateGroup(selectedGroup.id, { traffic_aggression: v / 100 })}
                                                        />
                                                    </div>
                                                    <button
                                                        type="button"
                                                        onClick={() => updateGroup(selectedGroup.id, { traffic_two_way: !(selectedGroup.traffic_two_way ?? false) })}
                                                        className={`px-3 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-widest whitespace-nowrap shrink-0 transition-all ${selectedGroup.traffic_two_way
                                                            ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40'
                                                            : 'bg-white/5 text-white/40 border border-white/10'
                                                            }`}
                                                    >
                                                        2-Way Traffic: {selectedGroup.traffic_two_way ? 'ON' : 'OFF'}
                                                    </button>
                                                </div>
                                            </div>
                                            {aiOverlay}
                                        </div>

                                        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.02] px-3 py-2.5">
                                            <div className="flex items-center gap-1.5 text-[10px] font-black uppercase tracking-wider text-white/80">
                                                <Trophy size={11} className={selectedGroup.overtake_enabled ? 'text-emerald-400' : 'text-white/40'} />
                                                <span>No Hesi Points HUD</span>
                                            </div>
                                            <div className="flex flex-wrap items-center gap-2 shrink-0">
                                                <select
                                                    value={selectedGroup.overtake_hud_style ?? 'nohesi'}
                                                    onChange={e => updateGroup(selectedGroup.id, { overtake_hud_style: e.target.value as 'nohesi' | 'ridge' | 'midnight' })}
                                                    className={`bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5 text-[10px] font-black uppercase tracking-wider text-white/80 outline-none focus:border-ridge-brand cursor-pointer transition-all ${selectedGroup.overtake_enabled ? '' : 'opacity-50'}`}
                                                    title="HUD style"
                                                >
                                                    <option value="nohesi" className="bg-[#121212]">No Hesi Pro</option>
                                                    <option value="ridge" className="bg-[#121212]">Ridge Apex</option>
                                                    <option value="midnight" className="bg-[#121212]">Midnight Neon</option>
                                                </select>
                                                <button
                                                    type="button"
                                                    onClick={() => updateGroup(selectedGroup.id, { overtake_leaderboard_enabled: !(selectedGroup.overtake_leaderboard_enabled ?? true) })}
                                                    className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-widest shrink-0 transition-all ${(selectedGroup.overtake_leaderboard_enabled ?? true)
                                                        ? 'bg-sky-500/20 text-sky-300 border border-sky-500/40'
                                                        : 'bg-white/5 text-white/40 border border-white/10 hover:border-white/20 hover:text-white/70'
                                                        } ${selectedGroup.overtake_enabled ? '' : 'opacity-50'}`}
                                                    title="Show or hide the Server Leaderboard beside the Points HUD"
                                                >
                                                    <Trophy size={10} /> Leaderboard: {(selectedGroup.overtake_leaderboard_enabled ?? true) ? 'ON' : 'OFF'}
                                                </button>
                                                <button
                                                    type="button"
                                                    onClick={() => updateGroup(selectedGroup.id, { overtake_enabled: !(selectedGroup.overtake_enabled ?? true) })}
                                                    className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-widest shrink-0 transition-all ${(selectedGroup.overtake_enabled ?? true)
                                                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shadow-lg shadow-emerald-500/10'
                                                        : 'bg-white/5 text-white/40 border border-white/10 hover:border-white/20 hover:text-white/70'
                                                        }`}
                                                >
                                                    <Zap size={10} /> Points HUD: {(selectedGroup.overtake_enabled ?? true) ? 'ON' : 'OFF'}
                                                </button>
                                            </div>
                                        </div>
                                    </div>
                                )
                            })()}
                        </div>


                    </div>
                ) : (
                    /* Empty state */
                    <div className="flex items-center justify-center h-full">
                        <div className="text-center">
                            <Settings size={48} className="mx-auto mb-4 text-white/10" />
                            <p className="text-lg font-black italic tracking-tighter uppercase opacity-20">Select a Session</p>
                            <p className="text-[10px] font-mono text-white/30 mt-2">Choose or create a session from the sidebar</p>
                        </div>
                    </div>
                )}
            </div>

            {/* Preview Config Modal */}
            {previewConfig && (() => {
                const tabContent: Record<'server_cfg' | 'extra_cfg' | 'entry_list' | 'csp_extra_options', { label: string; filename: string; text: string }> = {
                    server_cfg: { label: 'server_cfg.ini', filename: 'server_cfg.ini', text: previewConfig.config },
                    extra_cfg: { label: 'extra_cfg.yml', filename: 'extra_cfg.yml', text: previewConfig.extra_cfg },
                    entry_list: { label: 'entry_list.ini', filename: 'entry_list.ini', text: previewConfig.entry_list },
                    csp_extra_options: { label: 'csp_extra_options.ini', filename: 'csp_extra_options.ini', text: previewConfig.csp_extra_options || '' },
                }
                const active = tabContent[previewTab]
                return (
                    <div className="fixed inset-0 bg-black/80 z-[100] flex items-center justify-center p-8 backdrop-blur-sm">
                        <div className="bg-[#111] border border-white/10 rounded-2xl p-6 w-full max-w-4xl max-h-[90vh] flex flex-col shadow-2xl">
                            <div className="flex justify-between items-center mb-3">
                                <h3 className="text-lg font-black italic uppercase text-ridge-brand flex items-center gap-2">
                                    <Server size={18} /> Server Config Preview
                                </h3>
                                <button onClick={() => setPreviewConfig(null)} className="text-white/40 hover:text-white transition-colors">
                                    <X size={20} />
                                </button>
                            </div>
                            <div className="flex items-center gap-2 mb-3 border-b border-white/10 pb-2">
                                {(Object.keys(tabContent) as Array<'server_cfg' | 'extra_cfg' | 'entry_list' | 'csp_extra_options'>).map(key => (
                                    <button
                                        key={key}
                                        type="button"
                                        onClick={() => setPreviewTab(key)}
                                        className={`px-3 py-1.5 rounded-lg text-[10px] font-black uppercase tracking-wider transition-all ${previewTab === key
                                            ? 'bg-ridge-brand text-white'
                                            : 'bg-white/5 text-white/50 hover:text-white'
                                            }`}
                                    >
                                        {tabContent[key].label}
                                    </button>
                                ))}
                            </div>
                            <div className="flex-1 overflow-auto bg-black border border-white/5 rounded-xl p-4 mb-4">
                                <pre className="text-[10px] font-mono text-white/70 whitespace-pre-wrap">
                                    {active.text || `(No ${active.filename} content yet)`}
                                </pre>
                            </div>
                            <div className="flex justify-end gap-3">
                                <button onClick={() => setPreviewConfig(null)} className="px-4 py-2 rounded-xl text-xs font-bold text-white/50 hover:text-white transition-colors bg-white/5 hover:bg-white/10">
                                    Close
                                </button>
                                <button onClick={() => {
                                    const blob = new Blob([active.text], { type: 'text/plain' })
                                    const url = URL.createObjectURL(blob)
                                    const a = document.createElement('a')
                                    a.href = url
                                    a.download = active.filename
                                    a.click()
                                    URL.revokeObjectURL(url)
                                }} className="px-4 py-2 rounded-xl text-xs font-black uppercase tracking-widest text-white bg-ridge-brand/80 hover:bg-ridge-brand transition-colors flex items-center gap-2">
                                    <Download size={14} /> Download {active.filename}
                                </button>
                            </div>
                        </div>
                    </div>
                )
            })()}
        </div>
    )
}
