import { useState, useEffect, useMemo, useRef } from 'react'
import { Flag, Zap, Activity, Trophy, Crown, Timer, Play, Pause, MapPin, RotateCw } from 'lucide-react'
import {
    computeTightBounds,
    computeOptimalMapTransform,
    projectWorldToFittedPercent,
    type MapOrientationMode,
    type MapTransform,
    type TrackBounds,
} from './utils/trackMapFit'

interface DriverSessionStats {
    position: number
    color_index?: number
    driver_name?: string | null
    rig_id: string
    car?: string | null
    track?: string | null
    group_name?: string | null
    best_lap_time_ms?: number | null
    gap_ms: number
    total_laps: number
    last_lap_time_ms?: number | null
    timestamp?: number | null
    world_pos?: [number, number, number] | null
    speed_kph?: number | null
    normalized_pos?: number | null
    overtake_score?: number
    overtake_best?: number
    overtake_combo?: number
    overtakes?: number
    near_misses?: number
}

interface RaceSession {
    session_id: string
    track?: string | null
    track_layout?: string | null
    group_name?: string | null
    started_at?: number | null
    status: string
    overtake_enabled?: boolean
    ai_mode?: string
    drivers: DriverSessionStats[]
}

interface OvertakeEntry {
    id?: number
    rig_id: string
    driver_name?: string | null
    car?: string | null
    track?: string | null
    score: number
    best_combo?: number
    overtakes?: number
    near_misses?: number
    timestamp: number
}

interface HallOfFameEntry {
    driver: string
    wins?: number
    fastest_laps: number
    sessions_raced?: number
}

interface LobbyData {
    top_10_all_time: Array<{
        rig_id: string
        driver_name?: string | null
        car: string | null
        track: string | null
        timestamp: number
        lap: number
        lap_time_ms?: number | null
    }>
    top_10_today: Array<{
        rig_id: string
        driver_name?: string | null
        car: string | null
        track: string | null
        timestamp: number
        lap: number
        lap_time_ms?: number | null
    }>
    hall_of_fame: HallOfFameEntry[]
    overtake_all_time?: OvertakeEntry[]
    overtake_today?: OvertakeEntry[]
    active_rigs: Array<{
        rig_id: string
        driver_name?: string | null
        status: string
        selected_car: string | null
    }>
    active_servers?: Array<{
        group_id: string
        group_name: string
        track: string
        track_layout?: string | null
        ai_mode?: string
    }>
    total_rigs: number
    server_status: string
    sessions?: RaceSession[]
    current_session?: RaceSession | null
}

interface TrackMapInfo {
    track_id: string
    layout_id?: string | null
    has_map: boolean
    has_map_ini: boolean
    width: number | null
    height: number | null
    x_offset: number
    z_offset: number
    scale_factor: number
    margin: number
}

const DRIVER_COLORS = [
    '#ff4d2e', // Ridge orange-red
    '#22d3ee', // Cyan
    '#a855f7', // Purple
    '#facc15', // Amber yellow
    '#34d399', // Emerald
    '#f472b6', // Pink
    '#60a5fa', // Sky blue
    '#fb923c', // Orange
]

const getDriverColor = (index: number) => DRIVER_COLORS[Math.abs(index) % DRIVER_COLORS.length]

const formatCarName = (id: string) =>
    id ? id.replace(/^(ks_|ac_|acu_|rss_)/i, '').replace(/_/g, ' ').toUpperCase() : '—'

const formatTrack = (id: string) =>
    id ? id.replace(/^(ks_|ac_)/i, '').replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase()) : '—'

const formatTime = (totalMs?: number | null) => {
    if (!totalMs || totalMs <= 0) return '—'
    const mins = Math.floor(totalMs / 60000)
    const secs = Math.floor((totalMs % 60000) / 1000)
    const ms = totalMs % 1000
    return `${mins}:${String(secs).padStart(2, '0')}.${String(ms).padStart(3, '0')}`
}

const formatGap = (gapMs: number) => {
    if (gapMs === 0) return 'LEADER'
    return `+${(gapMs / 1000).toFixed(3)}s`
}

const formatPoints = (pts?: number | null) => {
    const val = Math.max(0, Math.floor(pts || 0))
    return val.toLocaleString('en-US')
}

export default function Lobby() {
    const [data, setData] = useState<LobbyData | null>(null)
    const [activeScreen, setActiveScreen] = useState<'sessions' | 'nohesi' | 'records'>('nohesi')
    const [focusedSessionIdx, setFocusedSessionIdx] = useState(0)
    const [autoRotate, setAutoRotate] = useState<boolean>(true)
    const [manualScreenOverride, setManualScreenOverride] = useState<boolean>(false)
    const [countdown, setCountdown] = useState<number>(18)
    const [mapInfo, setMapInfo] = useState<TrackMapInfo | null>(null)
    const [orientationMode, setOrientationMode] = useState<MapOrientationMode>('auto')
    const [mapBoxSize, setMapBoxSize] = useState<{ width: number; height: number }>({ width: 0, height: 0 })
    const [rawMapAsset, setRawMapAsset] = useState<{
        url: string
        img: HTMLImageElement
        natW: number
        natH: number
        bounds: TrackBounds | null
    } | null>(null)
    const mapContainerRef = useRef<HTMLDivElement | null>(null)
    const prevLiveRef = useRef<boolean>(false)

    const ROTATION_INTERVAL = 18
    const hasLiveActivity = useMemo(() => {
        const hasRacingSession = Boolean(data?.sessions?.some(s => s.status === 'racing'))
        const hasActiveServer = Boolean(
            (data?.active_servers && data.active_servers.length > 0) ||
            data?.server_status === 'online'
        )
        const hasActiveRigs = Boolean(data?.active_rigs && data.active_rigs.length > 0)
        return hasRacingSession || hasActiveServer || hasActiveRigs
    }, [data?.sessions, data?.active_servers, data?.server_status, data?.active_rigs])

    useEffect(() => {
        let es: EventSource | null = null
        let active = true
        let inFlight = false

        const fetchLobby = async () => {
            if (inFlight || !active) return
            inFlight = true
            try {
                const res = await fetch('/api/lobby', { cache: 'no-store' })
                if (!res.ok || !active) return
                const json = await res.json()
                if (active) setData(json)
            } catch (err) {
                console.error('Lobby fetch failed:', err)
            } finally {
                inFlight = false
            }
        }

        fetchLobby()

        try {
            es = new EventSource('/stream/live')
            es.addEventListener('state_update', () => {
                fetchLobby()
            })
        } catch {
            // Fallback polling handles updates
        }

        const interval = setInterval(fetchLobby, hasLiveActivity ? 1000 : 4000)
        return () => {
            active = false
            clearInterval(interval)
            es?.close()
        }
    }, [hasLiveActivity])

    const sessions = data?.sessions || []
    const safeSessionIdx = sessions.length > 0 ? Math.min(focusedSessionIdx, sessions.length - 1) : 0
    const activeSession = sessions[safeSessionIdx] || null

    // Lock Lobby TV onto Live Session while races or dedicated servers are actively open
    useEffect(() => {
        const wasLive = prevLiveRef.current
        prevLiveRef.current = hasLiveActivity

        if (hasLiveActivity && !wasLive) {
            setManualScreenOverride(false)
            setActiveScreen('sessions')
            const firstRacing = sessions.findIndex(s => s.status === 'racing')
            setFocusedSessionIdx(firstRacing >= 0 ? firstRacing : 0)
            setCountdown(ROTATION_INTERVAL)
            return
        }

        if (hasLiveActivity && !manualScreenOverride) {
            if (activeScreen !== 'sessions') {
                setActiveScreen('sessions')
            }
            if (sessions.length > 0 && sessions[safeSessionIdx]?.status !== 'racing') {
                const firstRacing = sessions.findIndex(s => s.status === 'racing')
                if (firstRacing >= 0) {
                    setFocusedSessionIdx(firstRacing)
                }
            }
            return
        }

        if (!hasLiveActivity) {
            if (wasLive) {
                setManualScreenOverride(false)
                setCountdown(ROTATION_INTERVAL)
            }
            if (activeScreen === 'sessions') {
                setActiveScreen('nohesi')
            }
        }
    }, [hasLiveActivity, manualScreenOverride, activeScreen, sessions, safeSessionIdx])

    // Fetch track map projection metadata whenever active track changes
    useEffect(() => {
        if (!activeSession?.track) {
            setMapInfo(null)
            return
        }
        const trackId = activeSession.track
        const layoutId = activeSession.track_layout || ''
        const url = layoutId
            ? `/api/tracks/${encodeURIComponent(trackId)}/${encodeURIComponent(layoutId)}/map-info`
            : `/api/tracks/${encodeURIComponent(trackId)}/map-info`

        let cancelled = false
        fetch(url)
            .then(r => (r.ok ? r.json() : null))
            .then(info => {
                if (!cancelled) setMapInfo(info)
            })
            .catch(() => {
                if (!cancelled) setMapInfo(null)
            })
        return () => {
            cancelled = true
        }
    }, [activeSession?.track, activeSession?.track_layout])

    const activeMapImgUrl = useMemo(() => {
        if (!activeSession?.track || !mapInfo?.has_map) return ''
        const trackId = activeSession.track
        const layoutId = activeSession.track_layout || ''
        return layoutId
            ? `/api/tracks/${encodeURIComponent(trackId)}/${encodeURIComponent(layoutId)}/map`
            : `/api/tracks/${encodeURIComponent(trackId)}/map`
    }, [activeSession?.track, activeSession?.track_layout, mapInfo?.has_map])

    // Reset manual orientation preference when switching tracks
    useEffect(() => {
        setOrientationMode('auto')
    }, [activeSession?.track, activeSession?.track_layout])

    // Track inner map panel dimensions so auto-crop & orientation fit the live viewport cleanly
    useEffect(() => {
        if (activeScreen !== 'sessions' || !activeSession?.track) return
        const el = mapContainerRef.current
        if (!el) return

        const updateSize = () => {
            const rect = el.getBoundingClientRect()
            const w = Math.max(0, Math.floor(rect.width - 24))
            const h = Math.max(0, Math.floor(rect.height - 24))
            setMapBoxSize(prev => (prev.width === w && prev.height === h ? prev : { width: w, height: h }))
        }
        updateSize()

        if (typeof ResizeObserver !== 'undefined') {
            const observer = new ResizeObserver(updateSize)
            observer.observe(el)
            return () => observer.disconnect()
        }
        window.addEventListener('resize', updateSize)
        return () => window.removeEventListener('resize', updateSize)
    }, [activeScreen, activeSession?.track, mapInfo?.has_map])

    // Load map PNG once per track and detect tight non-empty bounds for seamless auto-crop
    useEffect(() => {
        if (!activeMapImgUrl) {
            setRawMapAsset(null)
            return
        }
        let cancelled = false
        const img = new Image()
        img.onload = () => {
            if (cancelled) return
            const natW = img.naturalWidth || img.width
            const natH = img.naturalHeight || img.height
            let bounds: TrackBounds | null = null
            if (natW > 0 && natH > 0) {
                try {
                    const scanCanvas = document.createElement('canvas')
                    scanCanvas.width = natW
                    scanCanvas.height = natH
                    const sCtx = scanCanvas.getContext('2d')
                    if (sCtx) {
                        sCtx.drawImage(img, 0, 0)
                        const data = sCtx.getImageData(0, 0, natW, natH).data
                        bounds = computeTightBounds(data, natW, natH)
                    }
                } catch {
                    bounds = null
                }
            }
            setRawMapAsset({ url: activeMapImgUrl, img, natW, natH, bounds })
        }
        img.onerror = () => {
            if (!cancelled) setRawMapAsset(null)
        }
        img.src = activeMapImgUrl
        return () => {
            cancelled = true
        }
    }, [activeMapImgUrl])

    // Produce cropped, padded, and optionally 90°-rotated image matching container aspect
    const fittedMap = useMemo<{ dataUrl: string; transform: MapTransform } | null>(() => {
        if (!rawMapAsset || rawMapAsset.url !== activeMapImgUrl || rawMapAsset.natW <= 0 || rawMapAsset.natH <= 0) {
            return null
        }
        const boxW = mapBoxSize.width > 0 ? mapBoxSize.width : 840
        const boxH = mapBoxSize.height > 0 ? mapBoxSize.height : 640
        const transform = computeOptimalMapTransform({
            natW: rawMapAsset.natW,
            natH: rawMapAsset.natH,
            bounds: rawMapAsset.bounds,
            boxW,
            boxH,
            orientationMode,
        })
        try {
            const maxDim = Math.max(transform.outW, transform.outH, 1)
            const canvasScale = maxDim > 1600 ? 1600 / maxDim : 1
            const canvasW = Math.max(1, Math.round(transform.outW * canvasScale))
            const canvasH = Math.max(1, Math.round(transform.outH * canvasScale))
            const canvas = document.createElement('canvas')
            canvas.width = canvasW
            canvas.height = canvasH
            const ctx = canvas.getContext('2d')
            if (!ctx) return { dataUrl: rawMapAsset.url, transform }
            ctx.imageSmoothingEnabled = true
            ctx.imageSmoothingQuality = 'high'
            if (transform.rotated) {
                ctx.translate(canvasW, 0)
                ctx.rotate(Math.PI / 2)
            }
            const padS = transform.pad * canvasScale
            const cropWS = transform.cropW * canvasScale
            const cropHS = transform.cropH * canvasScale
            ctx.drawImage(
                rawMapAsset.img,
                transform.cropX,
                transform.cropY,
                transform.cropW,
                transform.cropH,
                padS,
                padS,
                cropWS,
                cropHS
            )
            return { dataUrl: canvas.toDataURL('image/png'), transform }
        } catch {
            return { dataUrl: rawMapAsset.url, transform }
        }
    }, [rawMapAsset, activeMapImgUrl, mapBoxSize, orientationMode])

    // Auto-rotation across No Hesi <-> Records when idle (never lands on empty Live Session)
    useEffect(() => {
        if (!autoRotate || hasLiveActivity) return
        const timer = setInterval(() => {
            setCountdown(prev => {
                if (prev <= 1) {
                    setActiveScreen(curr => (curr === 'nohesi' ? 'records' : 'nohesi'))
                    return ROTATION_INTERVAL
                }
                return prev - 1
            })
        }, 1000)
        return () => clearInterval(timer)
    }, [autoRotate, hasLiveActivity])

    useEffect(() => {
        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return
            if (e.key === '1' && hasLiveActivity) {
                setManualScreenOverride(false)
                setActiveScreen('sessions')
                setCountdown(ROTATION_INTERVAL)
            } else if (e.key === '2') {
                setManualScreenOverride(true)
                setActiveScreen('nohesi')
                setCountdown(ROTATION_INTERVAL)
            } else if (e.key === '3') {
                setManualScreenOverride(true)
                setActiveScreen('records')
                setCountdown(ROTATION_INTERVAL)
            } else if (e.key === ' ') {
                e.preventDefault()
                setAutoRotate(prev => !prev)
            }
        }
        window.addEventListener('keydown', handleKeyDown)
        return () => window.removeEventListener('keydown', handleKeyDown)
    }, [hasLiveActivity])

    if (!data) {
        return (
            <div className="h-screen w-screen bg-[#060608] flex items-center justify-center">
                <div className="animate-pulse text-white/25 font-black italic uppercase text-4xl tracking-tighter">
                    Connecting to Track Systems...
                </div>
            </div>
        )
    }

    const overtakeToday = data.overtake_today || []
    const overtakeAllTime = data.overtake_all_time || []

    const projectDriverDot = (drv: DriverSessionStats) => {
        if (!drv.world_pos || !mapInfo?.has_map_ini) {
            return null
        }
        return projectWorldToFittedPercent(drv.world_pos, mapInfo, fittedMap?.transform ?? null)
    }

    const cycleOrientationMode = () => {
        setOrientationMode(prev => (prev === 'auto' ? 'rotated' : prev === 'rotated' ? 'normal' : 'auto'))
    }

    const orientationLabel =
        orientationMode === 'auto' ? 'Auto' : orientationMode === 'rotated' ? '90°' : '0°'

    const renderMapPanel = (session: RaceSession) => {
        const trackId = session.track || ''
        const layoutId = session.track_layout || ''
        const mapImgUrl = layoutId
            ? `/api/tracks/${encodeURIComponent(trackId)}/${encodeURIComponent(layoutId)}/map`
            : `/api/tracks/${encodeURIComponent(trackId)}/map`
        const hasProjectedDots = session.drivers.some(d => projectDriverDot(d) !== null)

        return (
            <div className="bg-[#0b0b10] border border-white/10 rounded-3xl p-6 flex flex-col justify-between h-full shadow-2xl">
                <div className="flex items-center justify-between gap-3 mb-4">
                    <div className="flex items-center gap-3 min-w-0">
                        <div className="w-9 h-9 rounded-xl bg-ridge-brand/15 border border-ridge-brand/30 flex items-center justify-center shrink-0">
                            <MapPin size={18} className="text-ridge-brand" />
                        </div>
                        <div className="min-w-0">
                            <h3 className="text-lg font-black italic uppercase tracking-tight truncate">
                                {formatTrack(trackId)}
                            </h3>
                            <p className="text-[10px] font-bold uppercase tracking-widest text-white/40">
                                {session.overtake_enabled ? 'Live Highway Map' : 'Live Circuit Map'}
                            </p>
                        </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                        {mapInfo?.has_map && (
                            <button
                                type="button"
                                onClick={cycleOrientationMode}
                                title="Switch map orientation (Auto / 90° / 0°)"
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[10px] font-black uppercase tracking-widest bg-white/5 hover:bg-white/10 border border-white/10 text-white/65 hover:text-white transition-all"
                            >
                                <RotateCw size={11} />
                                <span>{orientationLabel}</span>
                            </button>
                        )}
                        <span className="px-3 py-1 rounded-full text-[10px] font-black uppercase tracking-widest bg-white/5 border border-white/10 text-white/60">
                            {session.drivers.length} {session.drivers.length === 1 ? 'Driver' : 'Drivers'}
                        </span>
                    </div>
                </div>

                {/* Map Canvas */}
                <div
                    ref={mapContainerRef}
                    className="flex-1 flex items-center justify-center min-h-[260px] rounded-2xl bg-[#07070b] border border-white/5 overflow-hidden p-3 relative"
                >
                    {mapInfo?.has_map ? (
                        fittedMap ? (
                            <div
                                className="relative shrink-0 leading-none"
                                style={{
                                    width: `${fittedMap.transform.renderW}px`,
                                    height: `${fittedMap.transform.renderH}px`,
                                }}
                            >
                                <img
                                    src={fittedMap.dataUrl}
                                    alt={formatTrack(trackId)}
                                    className="w-full h-full block select-none opacity-95 drop-shadow-[0_0_24px_rgba(255,255,255,0.10)]"
                                />
                                {hasProjectedDots &&
                                    session.drivers.map((drv, idx) => {
                                        const pt = projectDriverDot(drv)
                                        if (!pt) return null
                                        const col = getDriverColor(drv.color_index ?? idx)
                                        const shortLabel = (drv.driver_name || drv.rig_id).slice(0, 8)
                                        return (
                                            <div
                                                key={drv.rig_id}
                                                className="absolute -translate-x-1/2 -translate-y-1/2 transition-all duration-700 ease-linear pointer-events-none"
                                                style={{ left: `${pt.leftPct}%`, top: `${pt.topPct}%` }}
                                            >
                                                <div
                                                    className="w-4 h-4 rounded-full border-2 border-[#050507] shadow-lg"
                                                    style={{
                                                        backgroundColor: col,
                                                        boxShadow: `0 0 14px ${col}`,
                                                    }}
                                                />
                                                <span
                                                    className="absolute left-1/2 -translate-x-1/2 -top-5 px-1.5 py-0.5 rounded bg-black/85 border border-white/15 text-[9px] font-black uppercase tracking-wider whitespace-nowrap"
                                                    style={{ color: col }}
                                                >
                                                    {shortLabel}
                                                </span>
                                            </div>
                                        )
                                    })}
                            </div>
                        ) : (
                            <div className="relative max-w-full max-h-full flex items-center justify-center">
                                <div className="relative inline-block leading-none">
                                    <img
                                        src={mapImgUrl}
                                        alt={formatTrack(trackId)}
                                        className="block max-h-[58vh] max-w-full w-auto h-auto opacity-90 drop-shadow-[0_0_24px_rgba(255,255,255,0.08)]"
                                    />
                                </div>
                            </div>
                        )
                    ) : (
                        <div className="text-center text-white/25 space-y-2">
                            <MapPin size={34} className="mx-auto opacity-30" />
                            <p className="text-xs font-black uppercase tracking-widest">
                                Live Track Progress
                            </p>
                        </div>
                    )}
                </div>

                {/* Progress Strip (fallback / companion when dots aren't projected) */}
                {!hasProjectedDots && session.drivers.length > 0 && (
                    <div className="mt-4 space-y-2">
                        <div className="relative h-3 rounded-full bg-white/10 border border-white/10 overflow-visible">
                            {session.drivers.map((drv, idx) => {
                                const pct = Math.max(2, Math.min(98, (drv.normalized_pos ?? 0) * 100))
                                const col = getDriverColor(drv.color_index ?? idx)
                                return (
                                    <div
                                        key={drv.rig_id}
                                        className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-3.5 h-3.5 rounded-full border-2 border-[#060608] transition-all duration-700 ease-linear"
                                        style={{ left: `${pct}%`, backgroundColor: col, boxShadow: `0 0 10px ${col}` }}
                                        title={drv.driver_name || drv.rig_id}
                                    />
                                )
                            })}
                        </div>
                        <div className="flex justify-between text-[9px] font-black uppercase tracking-widest text-white/30">
                            <span>Start</span>
                            <span>Lap Progress</span>
                            <span>Finish</span>
                        </div>
                    </div>
                )}
            </div>
        )
    }

    const renderDriverRows = (session: RaceSession) => {
        const isNoHesi = Boolean(session.overtake_enabled)
        return (
            <div className="bg-[#0b0b10] border border-white/10 rounded-3xl p-6 flex flex-col h-full shadow-2xl overflow-hidden">
                <div className="flex items-center justify-between gap-2 pb-4 mb-4 border-b border-white/5">
                    <div className="flex items-center gap-3 min-w-0">
                        <span
                            className={`px-2.5 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest border shrink-0 ${
                                session.status === 'racing'
                                    ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35 animate-pulse'
                                    : 'bg-white/5 text-white/45 border-white/10'
                            }`}
                        >
                            {session.status === 'racing' ? '● Live' : 'Finished'}
                        </span>
                        <h2 className="text-xl font-black italic uppercase tracking-tight truncate">
                            {session.group_name || 'Active Session'}
                        </h2>
                    </div>
                    {isNoHesi && (
                        <span className="px-2.5 py-1 rounded-lg text-[9px] font-black uppercase tracking-widest bg-purple-500/20 text-purple-300 border border-purple-500/40 shrink-0">
                            No Hesi
                        </span>
                    )}
                </div>

                <div className="flex-1 overflow-y-auto space-y-2.5 pr-1">
                    {session.drivers.length > 0 ? (
                        session.drivers.map((d, idx) => {
                            const dotColor = getDriverColor(d.color_index ?? idx)
                            const hasLap = Boolean(d.best_lap_time_ms && d.best_lap_time_ms > 0)
                            return (
                                <div
                                    key={d.rig_id}
                                    className={`flex items-center gap-3.5 px-4 py-3 rounded-2xl border transition-all ${
                                        idx === 0
                                            ? 'bg-white/[0.06] border-white/20 shadow-lg'
                                            : 'bg-white/[0.02] border-white/5'
                                    }`}
                                >
                                    <div className="flex items-center gap-2 shrink-0 w-12">
                                        <span
                                            className="w-3 h-3 rounded-full shrink-0"
                                            style={{ backgroundColor: dotColor, boxShadow: `0 0 10px ${dotColor}` }}
                                        />
                                        <span
                                            className={`text-sm font-black italic tabular-nums ${
                                                idx === 0 ? 'text-white' : 'text-white/50'
                                            }`}
                                        >
                                            {idx === 0 && (isNoHesi || hasLap) ? (
                                                <Crown size={15} className="text-amber-400" />
                                            ) : (
                                                `P${idx + 1}`
                                            )}
                                        </span>
                                    </div>

                                    <div className="flex-1 min-w-0">
                                        <p className="text-base font-black italic uppercase tracking-tight truncate leading-tight">
                                            {d.driver_name || d.rig_id}
                                        </p>
                                        <div className="flex items-center gap-2 text-[9px] font-bold uppercase tracking-wider text-white/40 truncate">
                                            <span className="font-mono text-white/35">{d.rig_id}</span>
                                            {d.car && <span className="truncate">{formatCarName(d.car)}</span>}
                                        </div>
                                    </div>

                                    {isNoHesi ? (
                                        <div className="flex items-center gap-4 shrink-0 text-right">
                                            <div>
                                                <p className="text-[8px] font-black uppercase tracking-widest text-white/35">
                                                    Live
                                                </p>
                                                <p className="text-sm font-black italic tabular-nums text-white">
                                                    {formatPoints(d.overtake_score)}
                                                </p>
                                            </div>
                                            <div className="min-w-[78px]">
                                                <p className="text-[8px] font-black uppercase tracking-widest text-white/35">
                                                    Best
                                                </p>
                                                <p className="text-lg font-black italic tabular-nums text-purple-300">
                                                    {formatPoints(d.overtake_best)}
                                                </p>
                                            </div>
                                            <div className="px-2 py-1 rounded-lg bg-purple-500/20 border border-purple-500/35 text-[10px] font-black text-purple-200 tabular-nums min-w-[44px] text-center">
                                                {(d.overtake_combo ?? 1).toFixed(1)}X
                                            </div>
                                        </div>
                                    ) : (
                                        <div className="flex items-center gap-4 shrink-0 text-right">
                                            <div>
                                                <p className="text-[8px] font-black uppercase tracking-widest text-white/35">
                                                    Gap
                                                </p>
                                                <p
                                                    className={`text-xs font-black italic tabular-nums ${
                                                        !hasLap
                                                            ? 'text-white/25'
                                                            : idx === 0
                                                            ? 'text-emerald-300'
                                                            : 'text-amber-300'
                                                    }`}
                                                >
                                                    {hasLap ? formatGap(d.gap_ms) : '—'}
                                                </p>
                                            </div>
                                            <div className="min-w-[94px]">
                                                <p className="text-[8px] font-black uppercase tracking-widest text-white/35">
                                                    Best Lap
                                                </p>
                                                <p className="text-lg font-black italic tabular-nums text-white">
                                                    {formatTime(d.best_lap_time_ms)}
                                                </p>
                                            </div>
                                            <div className="text-[10px] font-mono text-white/40 min-w-[34px]">
                                                L{d.total_laps}
                                            </div>
                                        </div>
                                    )}
                                </div>
                            )
                        })
                    ) : (
                        <div className="py-16 text-center text-white/25">
                            <Timer size={30} className="mx-auto mb-2 opacity-40" />
                            <p className="text-xs font-black uppercase tracking-widest">Waiting for drivers...</p>
                        </div>
                    )}
                </div>
            </div>
        )
    }

    const renderLapList = (
        list: LobbyData['top_10_today'],
        title: string,
        icon: React.ReactNode,
        emptyMsg: string
    ) => (
        <div className="bg-[#0b0b10] border border-white/10 rounded-3xl p-6 flex flex-col overflow-hidden shadow-2xl">
            <h2 className="text-lg font-black italic uppercase tracking-tight mb-4 flex items-center gap-2.5 text-white/90 shrink-0">
                {icon} {title}
            </h2>
            <div className="flex-1 overflow-y-auto space-y-2.5 pr-1">
                {list.length > 0 ? (
                    list.map((entry, idx) => (
                        <div
                            key={`${entry.rig_id}-${entry.timestamp}-${idx}`}
                            className={`flex items-center gap-3.5 px-4 py-3 rounded-2xl border ${
                                idx === 0
                                    ? 'bg-ridge-brand/12 border-ridge-brand/50'
                                    : idx < 3
                                    ? 'bg-white/[0.04] border-white/10'
                                    : 'bg-white/[0.02] border-white/5'
                            }`}
                        >
                            <span
                                className={`text-lg font-black italic w-7 text-center shrink-0 ${
                                    idx === 0 ? 'text-ridge-brand' : idx < 3 ? 'text-white/70' : 'text-white/25'
                                }`}
                            >
                                {idx + 1}
                            </span>
                            <div className="flex-1 min-w-0">
                                <p className="text-base font-black italic uppercase tracking-tight truncate">
                                    {entry.driver_name || entry.rig_id}
                                </p>
                                <p className="text-[9px] font-bold uppercase tracking-wider text-white/40 truncate">
                                    {formatCarName(entry.car || '')}
                                    {entry.track ? `  •  ${formatTrack(entry.track)}` : ''}
                                </p>
                            </div>
                            <span className="text-lg font-black italic tabular-nums text-white shrink-0">
                                {formatTime(entry.lap_time_ms)}
                            </span>
                        </div>
                    ))
                ) : (
                    <div className="py-16 text-center text-white/20">
                        <Flag size={28} className="mx-auto mb-3 opacity-40" />
                        <p className="text-xs font-black uppercase tracking-widest">{emptyMsg}</p>
                    </div>
                )}
            </div>
        </div>
    )

    const renderOvertakeList = (
        list: OvertakeEntry[],
        title: string,
        accentClass: string,
        emptyMsg: string
    ) => (
        <div className="bg-[#0b0b10] border border-white/10 rounded-3xl p-6 flex flex-col overflow-hidden shadow-2xl">
            <h2 className="text-xl font-black italic uppercase tracking-tight mb-5 flex items-center gap-2.5 text-white/95 shrink-0">
                <Zap size={20} className={accentClass} /> {title}
            </h2>
            <div className="flex-1 overflow-y-auto space-y-3 pr-1">
                {list.length > 0 ? (
                    list.map((entry, idx) => (
                        <div
                            key={entry.id || `${entry.rig_id}-${idx}`}
                            className={`flex items-center gap-4 px-5 py-3.5 rounded-2xl border ${
                                idx === 0
                                    ? 'bg-purple-500/15 border-purple-400/50 shadow-lg shadow-purple-500/10'
                                    : idx < 3
                                    ? 'bg-white/[0.04] border-white/12'
                                    : 'bg-white/[0.02] border-white/5'
                            }`}
                        >
                            <span
                                className={`text-xl font-black italic w-8 text-center shrink-0 ${
                                    idx === 0 ? 'text-purple-300' : idx < 3 ? 'text-white/70' : 'text-white/25'
                                }`}
                            >
                                {idx === 0 ? <Crown size={20} className="inline text-amber-400" /> : idx + 1}
                            </span>
                            <div className="flex-1 min-w-0">
                                <p className="text-lg font-black italic uppercase tracking-tight truncate">
                                    {entry.driver_name || entry.rig_id}
                                </p>
                                <p className="text-[10px] font-bold uppercase tracking-wider text-white/40 truncate">
                                    {formatCarName(entry.car || '')}
                                    {entry.track ? `  •  ${formatTrack(entry.track)}` : ''}
                                </p>
                            </div>
                            <div className="flex items-center gap-4 shrink-0 text-right">
                                <div className="hidden sm:block">
                                    <p className="text-[8px] font-black uppercase tracking-widest text-white/35">
                                        Combo
                                    </p>
                                    <p className="text-xs font-black text-purple-300 tabular-nums">
                                        {(entry.best_combo ?? 1).toFixed(1)}X
                                    </p>
                                </div>
                                <div className="hidden sm:block">
                                    <p className="text-[8px] font-black uppercase tracking-widest text-white/35">
                                        Passes
                                    </p>
                                    <p className="text-xs font-black text-white/70 tabular-nums">
                                        {entry.overtakes ?? 0}
                                    </p>
                                </div>
                                <div className="min-w-[115px] rounded-xl bg-white text-[#07070b] px-3 py-1.5 text-center">
                                    <p className="text-lg font-black tabular-nums leading-none">
                                        {formatPoints(entry.score)}
                                    </p>
                                    <p className="text-[8px] font-black uppercase tracking-widest opacity-60">PTS</p>
                                </div>
                            </div>
                        </div>
                    ))
                ) : (
                    <div className="py-16 text-center text-white/20">
                        <Zap size={30} className="mx-auto mb-3 opacity-35" />
                        <p className="text-xs font-black uppercase tracking-widest">{emptyMsg}</p>
                    </div>
                )}
            </div>
        </div>
    )

    return (
        <div className="h-screen w-screen bg-[#050507] text-white overflow-hidden font-sans flex flex-col">
            {/* Slim Auto-Rotate / Live-Lock Bar */}
            <div className="w-full h-1 bg-white/5 shrink-0">
                <div
                    className={`h-full transition-all duration-1000 ease-linear ${
                        hasLiveActivity && activeScreen === 'sessions' ? 'bg-emerald-400' : 'bg-ridge-brand'
                    }`}
                    style={{
                        width:
                            hasLiveActivity && activeScreen === 'sessions'
                                ? '100%'
                                : autoRotate
                                ? `${((ROTATION_INTERVAL - countdown) / ROTATION_INTERVAL) * 100}%`
                                : '100%',
                    }}
                />
            </div>

            {/* Clean Broadcast Header */}
            <div className="flex justify-between items-center px-8 py-3.5 border-b border-white/5 shrink-0 bg-black/50">
                <div>
                    <h1 className="text-2xl font-black italic uppercase tracking-tighter leading-none">
                        <span className="text-ridge-brand">Ridge</span> Racing
                    </h1>
                    <p className="text-[9px] font-black uppercase tracking-[0.35em] text-white/35 mt-1">
                        Live Track Board
                    </p>
                </div>

                {/* View Switcher (shows Live Session only when a session is active) */}
                <div className="flex items-center gap-1 bg-white/[0.04] p-1 rounded-2xl border border-white/10">
                    {hasLiveActivity && (
                        <button
                            onClick={() => {
                                setManualScreenOverride(false)
                                setActiveScreen('sessions')
                                setCountdown(ROTATION_INTERVAL)
                            }}
                            className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-black uppercase tracking-wider transition-all ${
                                activeScreen === 'sessions'
                                    ? 'bg-ridge-brand text-white shadow-lg shadow-ridge-brand/25'
                                    : 'text-white/55 hover:text-white hover:bg-white/5'
                            }`}
                        >
                            <Flag size={14} /> Live Session
                        </button>
                    )}
                    <button
                        onClick={() => {
                            setManualScreenOverride(true)
                            setActiveScreen('nohesi')
                            setCountdown(ROTATION_INTERVAL)
                        }}
                        className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-black uppercase tracking-wider transition-all ${
                            activeScreen === 'nohesi'
                                ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/25'
                                : 'text-white/55 hover:text-white hover:bg-white/5'
                        }`}
                    >
                        <Zap size={14} /> No Hesi
                    </button>
                    <button
                        onClick={() => {
                            setManualScreenOverride(true)
                            setActiveScreen('records')
                            setCountdown(ROTATION_INTERVAL)
                        }}
                        className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-black uppercase tracking-wider transition-all ${
                            activeScreen === 'records'
                                ? 'bg-amber-500 text-black shadow-lg shadow-amber-500/25'
                                : 'text-white/55 hover:text-white hover:bg-white/5'
                        }`}
                    >
                        <Trophy size={14} /> Records
                    </button>
                </div>

                <div className="flex items-center gap-3">
                    {hasLiveActivity && activeScreen === 'sessions' ? (
                        <button
                            onClick={() => {
                                setManualScreenOverride(true)
                                setActiveScreen('nohesi')
                                setCountdown(ROTATION_INTERVAL)
                            }}
                            className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-[10px] font-black uppercase tracking-widest transition-all bg-emerald-500/15 border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/25"
                            title="Locked to Live Session while a server or race is open (click or press 2/3 to browse)"
                        >
                            <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                            <span>Live Locked</span>
                        </button>
                    ) : (
                        <button
                            onClick={() => setAutoRotate(prev => !prev)}
                            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-[10px] font-black uppercase tracking-widest transition-all ${
                                autoRotate
                                    ? 'bg-white/5 border-white/10 text-white/60 hover:bg-white/10'
                                    : 'bg-amber-500/15 border-amber-500/40 text-amber-300'
                            }`}
                            title="Pause or resume rotation (Space)"
                        >
                            {autoRotate ? <Pause size={12} /> : <Play size={12} />}
                            <span>{autoRotate ? `${countdown}s` : 'Paused'}</span>
                        </button>
                    )}
                    <div className="flex items-center gap-2 bg-white/[0.04] px-3 py-1.5 rounded-xl border border-white/10">
                        <span
                            className={`w-2 h-2 rounded-full ${
                                data.active_rigs.length > 0 ? 'bg-emerald-400 animate-pulse' : 'bg-white/25'
                            }`}
                        />
                        <span className="text-[10px] font-black uppercase tracking-widest text-white/70 tabular-nums">
                            {data.active_rigs.length} / {data.total_rigs} On Track
                        </span>
                    </div>
                </div>
            </div>

            {/* VIEW 1: LIVE TRACK MAP + STANDINGS */}
            {activeScreen === 'sessions' && (
                <div className="flex-1 p-6 flex flex-col gap-4 overflow-hidden">
                    {sessions.length > 1 && (
                        <div className="flex items-center gap-2 shrink-0">
                            {sessions.map((s, idx) => (
                                <button
                                    key={s.session_id}
                                    onClick={() => setFocusedSessionIdx(idx)}
                                    className={`px-3.5 py-1.5 rounded-xl text-[10px] font-black uppercase tracking-wider border transition-all ${
                                        idx === safeSessionIdx
                                            ? 'bg-white/10 border-white/25 text-white'
                                            : 'bg-white/[0.02] border-white/5 text-white/45 hover:text-white'
                                    }`}
                                >
                                    {s.group_name || `Session ${idx + 1}`}
                                </button>
                            ))}
                        </div>
                    )}

                    {activeSession ? (
                        <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 gap-6 min-h-0">
                            <div className="lg:col-span-7 min-h-0">{renderMapPanel(activeSession)}</div>
                            <div className="lg:col-span-5 min-h-0">{renderDriverRows(activeSession)}</div>
                        </div>
                    ) : (
                        <div className="flex-1 flex flex-col items-center justify-center text-center">
                            <Flag size={44} className="text-white/10 mb-4" />
                            <h3 className="text-2xl font-black italic uppercase tracking-tight text-white/45">
                                Waiting for Next Session
                            </h3>
                            <p className="text-xs font-bold uppercase tracking-widest text-white/25 mt-2">
                                Start a group to see live positions and standings here.
                            </p>
                        </div>
                    )}
                </div>
            )}

            {/* VIEW 2: NO HESI POINTS LEADERBOARD */}
            {activeScreen === 'nohesi' && (
                <div className="flex-1 p-6 grid grid-cols-1 lg:grid-cols-2 gap-6 min-h-0 overflow-hidden">
                    {renderOvertakeList(
                        overtakeToday,
                        "Today's Top Points",
                        'text-amber-400',
                        'No Points Scored Today'
                    )}
                    {renderOvertakeList(
                        overtakeAllTime,
                        'All-Time No Hesi',
                        'text-purple-400',
                        'No High Scores Yet'
                    )}
                </div>
            )}

            {/* VIEW 3: FACILITY RECORDS & TOP RACERS BY WINS */}
            {activeScreen === 'records' && (
                <div className="flex-1 p-6 grid grid-cols-1 lg:grid-cols-12 gap-6 min-h-0 overflow-hidden">
                    <div className="lg:col-span-4 min-h-0 flex flex-col">
                        {renderLapList(
                            data.top_10_today || [],
                            "Today's Fastest",
                            <Activity className="text-amber-400" size={20} />,
                            'No Laps Today'
                        )}
                    </div>
                    <div className="lg:col-span-4 min-h-0 flex flex-col">
                        {renderLapList(
                            data.top_10_all_time || [],
                            'All-Time Records',
                            <Trophy className="text-ridge-brand" size={20} />,
                            'No Records Yet'
                        )}
                    </div>
                    <div className="lg:col-span-4 bg-[#0b0b10] border border-white/10 rounded-3xl p-6 flex flex-col overflow-hidden shadow-2xl">
                        <h2 className="text-lg font-black italic uppercase tracking-tight mb-4 flex items-center gap-2.5 text-white/95 shrink-0">
                            <Crown size={20} className="text-amber-400" /> Top Racers (Wins)
                        </h2>
                        <div className="flex-1 overflow-y-auto space-y-2.5 pr-1">
                            {(data.hall_of_fame || []).length > 0 ? (
                                data.hall_of_fame.slice(0, 10).map((hof, idx) => {
                                    const winCount = hof.wins ?? hof.fastest_laps ?? 0
                                    return (
                                        <div
                                            key={`${hof.driver}-${idx}`}
                                            className={`flex items-center justify-between gap-3 px-4 py-3 rounded-2xl border ${
                                                idx === 0
                                                    ? 'bg-amber-500/12 border-amber-400/45'
                                                    : 'bg-white/[0.02] border-white/5'
                                            }`}
                                        >
                                            <div className="flex items-center gap-3 min-w-0">
                                                <span
                                                    className={`text-lg font-black italic w-7 text-center shrink-0 ${
                                                        idx === 0 ? 'text-amber-400' : 'text-white/35'
                                                    }`}
                                                >
                                                    #{idx + 1}
                                                </span>
                                                <div className="min-w-0">
                                                    <p className="text-base font-black italic uppercase tracking-tight truncate">
                                                        {hof.driver}
                                                    </p>
                                                    {typeof hof.sessions_raced === 'number' && (
                                                        <p className="text-[9px] font-bold uppercase tracking-wider text-white/35">
                                                            {hof.sessions_raced} {hof.sessions_raced === 1 ? 'Session' : 'Sessions'}
                                                        </p>
                                                    )}
                                                </div>
                                            </div>
                                            <div className="text-right shrink-0">
                                                <p className="text-xl font-black italic tabular-nums text-amber-300 leading-none">
                                                    {winCount}
                                                </p>
                                                <p className="text-[8px] font-black uppercase tracking-widest text-white/35">
                                                    {winCount === 1 ? 'Win' : 'Wins'}
                                                </p>
                                            </div>
                                        </div>
                                    )
                                })
                            ) : (
                                <div className="py-16 text-center text-white/20">
                                    <Crown size={28} className="mx-auto mb-3 opacity-35" />
                                    <p className="text-xs font-black uppercase tracking-widest">No Winners Yet</p>
                                </div>
                            )}
                        </div>
                    </div>
                </div>
            )}
        </div>
    )
}
