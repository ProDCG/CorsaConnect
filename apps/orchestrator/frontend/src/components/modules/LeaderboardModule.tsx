import React, { useState, useEffect, useCallback } from 'react'
import { Trophy, Palette, Eye, Filter, Trash, Search, Zap } from 'lucide-react'
import { useLiveStream } from '../../context/LiveStreamContext'
import { LeaderboardEntry } from '../../types'

interface OvertakeRow {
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

export const LeaderboardModule: React.FC<{
    leaderboard?: LeaderboardEntry[]
    onDeleteLap?: (id: number) => void
}> = ({ onDeleteLap }) => {
    const { top10Today, top10AllTime } = useLiveStream()
    const [selectedView, setSelectedView] = useState<'today' | 'all' | 'nohesi_today' | 'nohesi_all'>('today')
    const [searchQuery, setSearchQuery] = useState<string>('')
    const [selectedTheme, setSelectedTheme] = useState<'dark' | 'neon' | 'clean'>('dark')
    const [selectedTrack, setSelectedTrack] = useState<string>('all')
    const [overtakeRows, setOvertakeRows] = useState<OvertakeRow[]>([])

    const isNoHesi = selectedView === 'nohesi_today' || selectedView === 'nohesi_all'

    const fetchOvertake = useCallback(async () => {
        if (!isNoHesi) return
        const mode = selectedView === 'nohesi_today' ? 'today' : 'all'
        try {
            const res = await fetch(`/api/leaderboard/overtake?view=${mode}&limit=50`)
            if (res.ok) {
                const json = await res.json()
                setOvertakeRows(Array.isArray(json) ? json : [])
            }
        } catch {
            // Leave existing rows intact on temporary offline blip
        }
    }, [isNoHesi, selectedView])

    useEffect(() => {
        if (!isNoHesi) return
        fetchOvertake()
        const t = setInterval(fetchOvertake, 4000)
        return () => clearInterval(t)
    }, [isNoHesi, fetchOvertake])

    const deleteOvertakeRow = async (id: number) => {
        try {
            const res = await fetch(`/api/leaderboard/overtake/${id}`, { method: 'DELETE' })
            if (res.ok) fetchOvertake()
        } catch {
            // Ignore transient error
        }
    }

    const currentLapList = selectedView === 'today' ? top10Today : top10AllTime
    const activeTrackSource = isNoHesi ? overtakeRows : currentLapList
    const uniqueTracks = Array.from(new Set(activeTrackSource.map(e => e.track).filter(Boolean)))

    const matchesFilters = (entry: { driver_name?: string | null; car?: string | null; rig_id: string; track?: string | null }) => {
        if (selectedTrack !== 'all' && entry.track !== selectedTrack) return false
        if (searchQuery) {
            const q = searchQuery.toLowerCase()
            const nameMatch = (entry.driver_name || '').toLowerCase().includes(q)
            const carMatch = (entry.car || '').toLowerCase().includes(q)
            const rigMatch = (entry.rig_id || '').toLowerCase().includes(q)
            if (!nameMatch && !carMatch && !rigMatch) return false
        }
        return true
    }

    const filteredLaps = currentLapList.filter(matchesFilters)
    const filteredOvertake = overtakeRows.filter(matchesFilters)

    return (
        <div className="space-y-6">
            {/* Top Toolbar */}
            <div className="bg-ridge-panel/60 border border-white/10 rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
                <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-black uppercase tracking-wider text-white/50 mr-1">Mode:</span>
                    <button
                        onClick={() => setSelectedView('today')}
                        className={`px-3 py-1.5 rounded-xl text-xs font-bold uppercase tracking-wider transition-all ${
                            selectedView === 'today'
                                ? 'bg-amber-500 text-white shadow-lg shadow-amber-500/20'
                                : 'bg-white/5 hover:bg-white/10 text-white/60 hover:text-white'
                        }`}
                    >
                        Today&apos;s Best ({top10Today.length})
                    </button>
                    <button
                        onClick={() => setSelectedView('all')}
                        className={`px-3 py-1.5 rounded-xl text-xs font-bold uppercase tracking-wider transition-all ${
                            selectedView === 'all'
                                ? 'bg-ridge-brand text-white shadow-lg shadow-ridge-brand/30'
                                : 'bg-white/5 hover:bg-white/10 text-white/60 hover:text-white'
                        }`}
                    >
                        All-Time Laps ({top10AllTime.length})
                    </button>
                    <button
                        onClick={() => setSelectedView('nohesi_today')}
                        className={`px-3 py-1.5 rounded-xl text-xs font-bold uppercase tracking-wider transition-all flex items-center gap-1.5 ${
                            selectedView === 'nohesi_today'
                                ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/25'
                                : 'bg-white/5 hover:bg-white/10 text-white/60 hover:text-white'
                        }`}
                    >
                        <Zap size={12} /> No Hesi Today
                    </button>
                    <button
                        onClick={() => setSelectedView('nohesi_all')}
                        className={`px-3 py-1.5 rounded-xl text-xs font-bold uppercase tracking-wider transition-all flex items-center gap-1.5 ${
                            selectedView === 'nohesi_all'
                                ? 'bg-purple-500 text-white shadow-lg shadow-purple-500/25'
                                : 'bg-white/5 hover:bg-white/10 text-white/60 hover:text-white'
                        }`}
                    >
                        <Zap size={12} /> No Hesi All-Time
                    </button>
                </div>

                {/* Theme Selector for Preview */}
                <div className="flex items-center gap-2 bg-white/5 border border-white/10 rounded-xl p-1 text-xs">
                    <Palette size={14} className="text-white/40 ml-2" />
                    <span className="text-white/40 text-[11px] font-bold uppercase">Theme:</span>
                    {(['dark', 'neon', 'clean'] as const).map(theme => (
                        <button
                            key={theme}
                            onClick={() => setSelectedTheme(theme)}
                            className={`px-2.5 py-1 rounded-lg font-bold text-[11px] uppercase tracking-wider transition-all ${
                                selectedTheme === theme
                                    ? 'bg-ridge-brand text-white'
                                    : 'text-white/60 hover:text-white'
                            }`}
                        >
                            {theme}
                        </button>
                    ))}
                </div>
            </div>

            {/* Filter Bar */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="relative">
                    <Search size={16} className="absolute left-3.5 top-3.5 text-white/40 pointer-events-none" />
                    <input
                        type="text"
                        value={searchQuery}
                        onChange={e => setSearchQuery(e.target.value)}
                        placeholder="Search by driver, car, or rig ID..."
                        className="w-full bg-[#181818] border border-white/20 rounded-xl pl-10 pr-4 py-2.5 text-xs text-white placeholder-white/40 focus:outline-none focus:border-ridge-brand transition-colors"
                    />
                </div>

                <div className="flex items-center gap-2">
                    <Filter size={16} className="text-white/40 ml-2" />
                    <select
                        value={selectedTrack}
                        onChange={e => setSelectedTrack(e.target.value)}
                        className="w-full bg-[#181818] border border-white/20 rounded-xl px-4 py-2.5 text-xs text-white focus:outline-none focus:border-ridge-brand transition-colors"
                    >
                        <option value="all">All Tracks ({uniqueTracks.length})</option>
                        {uniqueTracks.map(t => (
                            <option key={t as string} value={t as string}>{t}</option>
                        ))}
                    </select>
                </div>
            </div>

            {/* Main Content */}
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                <div className="lg:col-span-2 bg-ridge-panel/60 border border-white/10 rounded-2xl overflow-hidden">
                    <div className="p-4 border-b border-white/10 flex items-center justify-between">
                        <div className="flex items-center gap-2">
                            {isNoHesi ? (
                                <Zap size={18} className="text-purple-400" />
                            ) : (
                                <Trophy size={18} className="text-amber-400" />
                            )}
                            <h3 className="text-sm font-black text-white uppercase tracking-wider">
                                {selectedView === 'today'
                                    ? "Today's Fastest Laps"
                                    : selectedView === 'all'
                                    ? 'All-Time Lap Records'
                                    : selectedView === 'nohesi_today'
                                    ? "Today's No Hesi Points"
                                    : 'All-Time No Hesi Records'}
                            </h3>
                        </div>
                        <span className="text-[11px] text-white/40">
                            {isNoHesi ? filteredOvertake.length : filteredLaps.length} Results
                        </span>
                    </div>

                    <div className="overflow-x-auto">
                        {isNoHesi ? (
                            <table className="w-full text-left text-xs">
                                <thead className="bg-white/5 text-white/40 uppercase tracking-wider text-[10px]">
                                    <tr>
                                        <th className="py-3 px-4">Pos</th>
                                        <th className="py-3 px-4">Driver</th>
                                        <th className="py-3 px-4">Car</th>
                                        <th className="py-3 px-4">Track</th>
                                        <th className="py-3 px-4 text-right">Combo</th>
                                        <th className="py-3 px-4 text-right">Passes</th>
                                        <th className="py-3 px-4 text-right">Points</th>
                                        <th className="py-3 px-4 text-center">Action</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-white/5">
                                    {filteredOvertake.length === 0 ? (
                                        <tr>
                                            <td colSpan={8} className="py-8 text-center text-white/30 text-xs">
                                                No No Hesi scores recorded yet.
                                            </td>
                                        </tr>
                                    ) : (
                                        filteredOvertake.map((row, idx) => (
                                            <tr key={row.id || idx} className="hover:bg-white/5 transition-colors">
                                                <td className="py-3 px-4 font-black">
                                                    <span className={idx === 0 ? 'text-amber-400' : idx < 3 ? 'text-white/80' : 'text-white/40'}>
                                                        #{idx + 1}
                                                    </span>
                                                </td>
                                                <td className="py-3 px-4 font-bold text-white">
                                                    {row.driver_name || row.rig_id}
                                                    <span className="text-white/30 block text-[10px] font-normal">{row.rig_id}</span>
                                                </td>
                                                <td className="py-3 px-4 text-white/70 truncate max-w-[140px]">
                                                    {row.car || '—'}
                                                </td>
                                                <td className="py-3 px-4 text-white/60 capitalize">
                                                    {row.track || '—'}
                                                </td>
                                                <td className="py-3 px-4 text-right font-mono text-purple-300 font-bold">
                                                    {(row.best_combo ?? 1).toFixed(1)}X
                                                </td>
                                                <td className="py-3 px-4 text-right font-mono text-white/70">
                                                    {row.overtakes ?? 0}
                                                </td>
                                                <td className="py-3 px-4 text-right font-mono font-black text-emerald-400">
                                                    {Math.floor(row.score || 0).toLocaleString('en-US')}
                                                </td>
                                                <td className="py-3 px-4 text-center">
                                                    {row.id && (
                                                        <button
                                                            onClick={() => deleteOvertakeRow(row.id!)}
                                                            className="text-red-400/60 hover:text-red-400 p-1 rounded transition-colors"
                                                            title="Delete Score"
                                                        >
                                                            <Trash size={13} />
                                                        </button>
                                                    )}
                                                </td>
                                            </tr>
                                        ))
                                    )}
                                </tbody>
                            </table>
                        ) : (
                            <table className="w-full text-left text-xs">
                                <thead className="bg-white/5 text-white/40 uppercase tracking-wider text-[10px]">
                                    <tr>
                                        <th className="py-3 px-4">Pos</th>
                                        <th className="py-3 px-4">Driver</th>
                                        <th className="py-3 px-4">Car</th>
                                        <th className="py-3 px-4">Track</th>
                                        <th className="py-3 px-4 text-right">Best Lap</th>
                                        <th className="py-3 px-4 text-center">Action</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-white/5">
                                    {filteredLaps.length === 0 ? (
                                        <tr>
                                            <td colSpan={6} className="py-8 text-center text-white/30 text-xs">
                                                No lap records match the selected filters.
                                            </td>
                                        </tr>
                                    ) : (
                                        filteredLaps.map((lap, idx) => {
                                            const ms = lap.lap_time_ms || 0
                                            const mins = Math.floor(ms / 60000)
                                            const secs = ((ms % 60000) / 1000).toFixed(3)
                                            const formattedTime = `${mins}:${Number(secs) < 10 ? '0' : ''}${secs}`

                                            return (
                                                <tr key={lap.id || idx} className="hover:bg-white/5 transition-colors">
                                                    <td className="py-3 px-4 font-black">
                                                        <span className={idx === 0 ? 'text-amber-400' : idx < 3 ? 'text-white/80' : 'text-white/40'}>
                                                            #{idx + 1}
                                                        </span>
                                                    </td>
                                                    <td className="py-3 px-4 font-bold text-white">
                                                        {lap.driver_name || 'Driver'}
                                                        <span className="text-white/30 block text-[10px] font-normal">{lap.rig_id}</span>
                                                    </td>
                                                    <td className="py-3 px-4 text-white/70 truncate max-w-[140px]">
                                                        {lap.car || '—'}
                                                    </td>
                                                    <td className="py-3 px-4 text-white/60 capitalize">
                                                        {lap.track || '—'}
                                                    </td>
                                                    <td className="py-3 px-4 text-right font-mono font-black text-emerald-400">
                                                        {formattedTime}
                                                    </td>
                                                    <td className="py-3 px-4 text-center">
                                                        {lap.id && onDeleteLap && (
                                                            <button
                                                                onClick={() => onDeleteLap(lap.id!)}
                                                                className="text-red-400/60 hover:text-red-400 p-1 rounded transition-colors"
                                                                title="Delete Lap"
                                                            >
                                                                <Trash size={13} />
                                                            </button>
                                                        )}
                                                    </td>
                                                </tr>
                                            )
                                        })
                                    )}
                                </tbody>
                            </table>
                        )}
                    </div>
                </div>

                {/* Live TV Preview Pane */}
                <div className="lg:col-span-1 bg-ridge-panel/60 border border-white/10 rounded-2xl p-5 flex flex-col justify-between">
                    <div>
                        <div className="flex items-center gap-2 mb-3">
                            <Eye size={16} className="text-indigo-400" />
                            <h4 className="text-xs font-black text-white uppercase tracking-wider">Lobby TV Live Preview</h4>
                        </div>
                        <p className="text-[11px] text-white/50 mb-4">
                            Preview of the lounge TV display in <strong>{selectedTheme.toUpperCase()}</strong> style.
                        </p>

                        <div
                            className={`rounded-xl border p-4 space-y-3 font-mono text-xs ${
                                selectedTheme === 'neon'
                                    ? 'bg-indigo-950/80 border-cyan-500/50 text-cyan-300'
                                    : selectedTheme === 'clean'
                                    ? 'bg-slate-900 border-white/20 text-white'
                                    : 'bg-black/90 border-white/10 text-white'
                            }`}
                        >
                            <div className="flex items-center justify-between border-b border-white/10 pb-2 text-[10px] uppercase font-black">
                                <span>{isNoHesi ? 'NO HESI BOARD' : 'THE RIDGE RACING'}</span>
                                <span className="text-emerald-400">● LIVE</span>
                            </div>

                            <div className="space-y-1.5 text-[11px]">
                                {isNoHesi
                                    ? filteredOvertake.slice(0, 5).map((r, i) => (
                                          <div key={i} className="flex justify-between items-center py-1 border-b border-white/5">
                                              <span>#{i + 1} {r.driver_name || r.rig_id}</span>
                                              <span className="text-purple-300 font-bold">
                                                  {Math.floor(r.score || 0).toLocaleString('en-US')} PTS
                                              </span>
                                          </div>
                                      ))
                                    : filteredLaps.slice(0, 5).map((l, i) => (
                                          <div key={i} className="flex justify-between items-center py-1 border-b border-white/5">
                                              <span>#{i + 1} {l.driver_name || 'Driver'}</span>
                                              <span className="text-emerald-400 font-bold">
                                                  {l.lap_time_ms ? `${(l.lap_time_ms / 1000).toFixed(2)}s` : '--'}
                                              </span>
                                          </div>
                                      ))}
                            </div>
                        </div>
                    </div>

                    <div className="mt-4 pt-3 border-t border-white/5">
                        <a
                            href="/lobby"
                            target="_blank"
                            rel="noreferrer"
                            className="w-full py-2 bg-white/5 hover:bg-white/10 border border-white/10 rounded-xl text-center text-xs font-bold text-white block uppercase tracking-wider transition-all"
                        >
                            Open Dedicated TV Feed (/lobby)
                        </a>
                    </div>
                </div>
            </div>
        </div>
    )
}
