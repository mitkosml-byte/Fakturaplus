import { ACTIVE_THEME } from './activeTheme';
import { PALETTES } from './palettes';

/**
 * Shared color palette for Фактура+.
 *
 * Every screen previously wrote these same hex values directly inside its
 * own StyleSheet.create({...}) - #8B5CF6 alone appeared 47 times in just
 * stats.tsx. That made a rebrand or a light/dark toggle mean touching
 * dozens of files instead of one. Import COLORS and reference the named
 * constant instead of a raw hex literal - and withAlpha(COLORS.x, a) for
 * a see-through tint of one, never an 'rgba(...)' of its numbers.
 *
 * The accent and the surfaces are the person's own colour style
 * (theme/palettes), chosen once as the app starts; the text and the
 * status colours are the same in every style.
 */
const palette = PALETTES[ACTIVE_THEME];

export const COLORS = {
  // Brand accent - primary buttons, active tabs/chips, links.
  primary: palette.primary,
  // Lighter tint of the brand accent - headings/labels on a dark card
  // that still need to read as "on-brand" without full button contrast.
  primaryLight: palette.primaryLight,
  // The two ends of an accent gradient (the scan button, Home's tiles).
  primaryDark: palette.primaryDark,
  primarySoft: palette.primarySoft,

  // Surfaces, darkest to lightest.
  background: palette.background,
  // The deeper veil over a screen's photo.
  backgroundDeep: palette.backgroundDeep,
  surface: palette.surface,
  border: palette.border,
  borderLight: palette.borderLight,

  // Text, darkest/most muted to lightest.
  textMuted: '#64748B',
  textSecondary: '#94A3B8',
  textSubtle: '#CBD5E1',
  textLight: '#E2E8F0',

  // Status colors.
  success: '#10B981',
  successLight: '#6EE7B7',
  warning: '#F59E0B',
  warningLight: '#FEF3C7',
  warningDark: '#D97706',
  danger: '#EF4444',
  info: '#3B82F6',

  // Rare accents (chart palette, rank badges).
  pink: '#EC4899',
  indigo: '#6366F1',
  teal: '#14B8A6',
  orange: '#F97316',
  lime: '#84CC16',
  bronze: '#CD7F32',
} as const;

// Cycling palette for multi-series charts (stats.tsx) - one place to
// reorder/extend instead of a hex array duplicating names above.
export const CHART_PALETTE: string[] = [
  COLORS.primary,
  COLORS.success,
  COLORS.warning,
  COLORS.danger,
  COLORS.info,
  COLORS.pink,
  COLORS.teal,
  COLORS.orange,
  COLORS.indigo,
  COLORS.lime,
];

/** A colour of the palette, see-through: 'rgba(r, g, b, alpha)' of a
 * '#RRGGBB' colour. */
export function withAlpha(color: string, alpha: number): string {
  const hex = color.replace('#', '');
  const r = parseInt(hex.slice(0, 2), 16);
  const g = parseInt(hex.slice(2, 4), 16);
  const b = parseInt(hex.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}
