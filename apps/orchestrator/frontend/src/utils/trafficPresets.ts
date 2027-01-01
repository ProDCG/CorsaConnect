export interface TrafficPreset {
    id: 'light' | 'medium' | 'heavy' | 'dense'
    label: string
    subtitle: string
    density: number
    pool: number
    maxSpeed: number
    aggression: number
    activeClass: string
}

export const NO_HESI_TRAFFIC_PRESETS: readonly TrafficPreset[] = [
    {
        id: 'light',
        label: 'Light',
        subtitle: '10/p · 20 pool',
        density: 10,
        pool: 20,
        maxSpeed: 110,
        aggression: 0.50,
        activeClass: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/45 shadow-lg shadow-emerald-500/10',
    },
    {
        id: 'medium',
        label: 'Medium',
        subtitle: '16/p · 30 pool',
        density: 16,
        pool: 30,
        maxSpeed: 120,
        aggression: 0.75,
        activeClass: 'bg-sky-500/20 text-sky-300 border-sky-500/45 shadow-lg shadow-sky-500/10',
    },
    {
        id: 'heavy',
        label: 'Heavy',
        subtitle: '24/p · 40 pool',
        density: 24,
        pool: 40,
        maxSpeed: 125,
        aggression: 0.95,
        activeClass: 'bg-amber-500/20 text-amber-300 border-amber-500/45 shadow-lg shadow-amber-500/10',
    },
    {
        id: 'dense',
        label: 'Dense',
        subtitle: '32/p · 50 pool',
        density: 32,
        pool: 50,
        maxSpeed: 135,
        aggression: 1.00,
        activeClass: 'bg-ridge-brand/25 text-ridge-brand border-ridge-brand/60 shadow-lg shadow-ridge-brand/10',
    },
] as const
