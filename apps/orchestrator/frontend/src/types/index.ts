export interface Rig {
    rig_id: string
    ip: string
    status: 'idle' | 'racing' | 'offline' | 'setup' | 'ready'
    mode?: 'lockout' | 'freeuse'
    selected_car?: string | null
    driver_name?: string | null
    driver_email?: string | null
    driver_uuid?: string | null
    current_session_id?: string | null
    checkin_url?: string | null
    checkin_status?: 'pending' | 'claimed' | 'expired' | null
    checkin_expires_at?: number | null
    show_qr?: boolean
    cpu_temp: number
    mod_version: string
    last_seen: number
    telemetry?: {
        velocity?: [number, number, number]
        speed_kmh?: number
        gear?: string | number
        rpms?: number
        max_rpm?: number
        gas?: number
        brake?: number
        completed_laps?: number
        current_lap?: number
        total_laps?: number
        last_lap_time?: number | string
        best_lap_time?: number | string
        current_lap_time?: number | string
        is_lap_valid?: boolean
        normalized_pos?: number
        [key: string]: any
    }
    simhub_connected?: boolean
    mumble_connected?: boolean
    steam_connected?: boolean
    moza_connected?: boolean
    simcube_connected?: boolean
    mumble_channel?: string | null
    group_id?: string | null
}

export interface RigGroup {
    id: string
    name: string
    mode: 'racing' | 'nohesi' | 'multiplayer' | 'solo'
    rig_ids: string[]
    track: string
    track_layout?: string | null
    weather: string
    car_pool: string[]
    ai_count: number
    ai_difficulty: number
    practice_enabled?: boolean
    practice_time?: number
    qualy_enabled?: boolean
    qualy_time?: number
    race_enabled?: boolean
    race_laps?: number
    penalties_enabled?: boolean
    unlimited_fuel?: boolean
    damage_enabled?: boolean
    allow_wrong_way?: boolean
    sun_angle?: number
    time_mult?: number
    session_duration_min?: number
    ambient_temp?: number
    track_grip?: number
    freeplay?: boolean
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

export interface Driver {
    id?: number
    driver_uuid: string
    display_name: string
    email?: string | null
    phone?: string | null
    created_at?: number
}

export interface LeaderboardEntry {
    id?: number
    rig_id: string
    driver_name?: string | null
    driver_email?: string | null
    driver_uuid?: string | null
    car?: string | null
    track?: string | null
    weather?: string | null
    group_name?: string | null
    session_type?: string | null
    lap: number
    lap_time_ms?: number | null
    session_id?: string | null
    timestamp: number
    notification_pending?: boolean
    is_valid?: boolean
}

export interface GlobalSettings {
    practice_time: number
    qualy_time: number
    race_laps: number
    race_time: number
    allow_drs: boolean
    selected_track: string
    selected_weather: string
    content_folder: string
    sync_source_path?: string
    sync_target_path?: string
    enable_csp: boolean
    discord_webhook_url?: string | null
    discord_channel_name?: string | null
    discord_notify_records?: boolean
    discord_notify_podiums?: boolean

    // Discord Debug Webhook & Granular Filters
    discord_debug_webhook_url?: string | null
    discord_debug_channel_name?: string | null
    discord_debug_race_start?: boolean
    discord_debug_race_stop?: boolean
    discord_debug_lap_complete?: boolean
    discord_debug_invalid_laps?: boolean
    discord_debug_checkin?: boolean
    discord_debug_api_sync?: boolean
    discord_debug_include_telemetry?: boolean
    discord_debug_include_driver?: boolean
    discord_debug_include_session?: boolean

    // Ridge Sim Racing API
    ridge_api_url?: string
    ridge_api_key?: string | null
    ridge_test_mode?: boolean
    ridge_auto_sync?: boolean
    ridge_poll_interval_sec?: number
    ridge_qr_ttl_sec?: number
    ridge_show_qr_on_rigs?: boolean

    // AssettoServer & UDP Bridge Settings
    server_backend?: 'auto' | 'assettoserver' | 'acserver'
    assettoserver_path?: string
    udp_plugin_base_port?: number
}

export interface Branding {
    logo_url: string
    video_url: string
}

export interface MapCategories {
    racing: string[]
    nohesi: string[]
}

export interface Preset {
    id: string
    name: string
    mode?: 'racing' | 'nohesi' | 'multiplayer' | 'solo'
    track: string
    track_layout?: string | null
    weather: string
    practice_time: number
    qualy_time: number
    race_laps: number
    race_time: number
    allow_drs: boolean
    selected_car?: string | null
    car_pool: string[]
    ai_mode?: 'off' | 'race' | 'traffic' | null
    ai_count?: number | null
    ai_difficulty?: number | null
    traffic_density?: number | null
    traffic_max_speed_kph?: number | null
    traffic_aggression?: number | null
    traffic_two_way?: boolean | null
    overtake_enabled?: boolean | null
    freeplay?: boolean | null
    practice_enabled?: boolean | null
    qualy_enabled?: boolean | null
    race_enabled?: boolean | null
}

export interface AdminCommsStatus {
    username: string
    server_running: boolean
    bot_connected: boolean
    client_installed: boolean
    client_running: boolean
    connected: boolean
    connecting: boolean
    channel?: string | null
    target_channel?: string | null
    is_muted: boolean
    is_server_muted: boolean
    is_self_muted: boolean
    is_deafened: boolean
    host: string
    port: number
    mumble_url: string
    local_mumble_url: string
    channels: string[]
    room_counts: Record<string, number>
    download_url: string
}

export interface StreamSnapshot {
    timestamp: number
    server_status: 'online' | 'offline'
    rigs: Rig[]
    active_rigs_count: number
    idle_rigs_count: number
    setup_rigs_count: number
    total_rigs_count: number
    groups: RigGroup[]
    sessions: any[]
    active_session: any
    top_10_today: LeaderboardEntry[]
    top_10_all_time: LeaderboardEntry[]
    admin_comms?: AdminCommsStatus | null
    health: {
        heartbeats_ok: boolean
        telemetry_ok: boolean
        server_status: string
    }
}
