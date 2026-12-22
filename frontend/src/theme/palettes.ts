// The colour styles a person can choose for themselves (Акаунт → Външен
// вид): the accent of buttons, tabs and links, the surfaces of the cards,
// and the sky behind the screens. Green, red and amber keep their meaning
// in every style - profit, loss, a warning - so no style is green or red
// itself, and the accent of each is dark enough to carry white text.

export type ThemeKey = 'sky' | 'indigo' | 'ocean' | 'sunset' | 'graphite';

export const THEME_KEYS: ThemeKey[] = ['sky', 'indigo', 'ocean', 'sunset', 'graphite'];

export type Palette = {
  // Buttons, active tabs and chips, links.
  primary: string;
  // Headings and labels on a dark card that still read as the accent.
  primaryLight: string;
  // The two ends of an accent gradient (the scan button, Home's tiles).
  primaryDark: string;
  primarySoft: string;
  background: string;
  // The deeper veil over a screen's photo.
  backgroundDeep: string;
  surface: string;
  border: string;
  borderLight: string;
  // A sky of its own - the greeting card and the glow behind the screens.
  // None: they follow the time of day.
  sky: [string, string] | null;
  glow: [string, string] | null;
};

export const PALETTES: Record<ThemeKey, Palette> = {
  // The sky of the day - as the program always looked.
  sky: {
    primary: '#8B5CF6',
    primaryLight: '#C4B5FD',
    primaryDark: '#7C3AED',
    primarySoft: '#A78BFA',
    background: '#0F172A',
    backgroundDeep: '#0A0F1C',
    surface: '#1E293B',
    border: '#334155',
    borderLight: '#475569',
    sky: null,
    glow: null,
  },
  indigo: {
    primary: '#6366F1',
    primaryLight: '#C7D2FE',
    primaryDark: '#4F46E5',
    primarySoft: '#818CF8',
    background: '#0B1020',
    backgroundDeep: '#070A15',
    surface: '#161D35',
    border: '#26304F',
    borderLight: '#3A4466',
    sky: ['#1E1B4B', '#0B1020'],
    glow: ['#6366F1', '#1D4ED8'],
  },
  ocean: {
    primary: '#0891B2',
    primaryLight: '#A5F3FC',
    primaryDark: '#0E7490',
    primarySoft: '#22D3EE',
    background: '#071A24',
    backgroundDeep: '#041118',
    surface: '#0F2C3A',
    border: '#1B4152',
    borderLight: '#2A5568',
    sky: ['#0E4A62', '#071A24'],
    glow: ['#06B6D4', '#0EA5E9'],
  },
  sunset: {
    primary: '#C026D3',
    primaryLight: '#F5D0FE',
    primaryDark: '#A21CAF',
    primarySoft: '#E879F9',
    background: '#1A0F1F',
    backgroundDeep: '#120A16',
    surface: '#2A1A31',
    border: '#3F2847',
    borderLight: '#56385F',
    sky: ['#5B2142', '#1A0F1F'],
    glow: ['#D946EF', '#F97316'],
  },
  graphite: {
    primary: '#2563EB',
    primaryLight: '#BFDBFE',
    primaryDark: '#1D4ED8',
    primarySoft: '#60A5FA',
    background: '#0E0F12',
    backgroundDeep: '#08090B',
    surface: '#1A1C21',
    border: '#2A2D34',
    borderLight: '#3A3E47',
    sky: ['#2A2D34', '#0E0F12'],
    glow: ['#64748B', '#334155'],
  },
};
