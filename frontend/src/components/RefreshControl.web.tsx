// Pull down to refresh, in the browser. react-native-web's RefreshControl
// draws nothing and does nothing, so in a phone's browser no screen could be
// refreshed by pulling it down - only by reloading the whole app. (Its
// wrapper also took the scroll view's padding, doubling it.)
//
// The web ScrollView wraps itself in the control it is given; this one
// follows the finger when the list is at its top and pulled down: the
// refresh sign turning as it is pulled, in colour once far enough, and on
// letting go the screen's own refresh, with a spinner until it is done.
// Scrolling, taps and a pull that starts lower in the list are left alone.
import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, RefreshControlProps, StyleSheet, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { COLORS } from '../theme/colors';

// How far (after the resistance) a pull must go to refresh, and its most.
const THRESHOLD = 64;
const MAX_PULL = 100;
const RESISTANCE = 0.5;
// Moved less than this: still a tap, not a pull.
const SLOP = 6;
// The wrapper keeps only how the scroll view sits in its parent; its
// padding, background and the like stay on the scroll view itself.
const LAYOUT_KEYS = new Set([
  'flex', 'flexGrow', 'flexShrink', 'flexBasis', 'height', 'minHeight', 'maxHeight',
  'width', 'minWidth', 'maxWidth', 'alignSelf', 'position', 'top', 'bottom', 'left', 'right', 'zIndex',
]);

type Props = RefreshControlProps & { children?: React.ReactNode };

export function RefreshControl({ refreshing, onRefresh, enabled = true, tintColor, children, style }: Props) {
  const wrapRef = useRef<any>(null);
  const contentRef = useRef<any>(null);
  const [pull, setPull] = useState(0);
  const gesture = useRef({ startY: null as number | null, pulling: false, pull: 0, pulledAt: 0 });
  const latest = useRef({ refreshing, onRefresh });
  latest.current = { refreshing, onRefresh };

  useEffect(() => {
    const node = wrapRef.current as HTMLElement | null;
    if (!node || !enabled || typeof node.addEventListener !== 'function') return undefined;
    // The scroll view this control wraps.
    const scroller = () => (contentRef.current as HTMLElement | null)?.firstElementChild as HTMLElement | null;
    const atTop = () => (scroller()?.scrollTop ?? 0) <= 0;
    const stop = () => {
      const g = gesture.current;
      g.startY = null;
      if (g.pulling) {
        g.pulling = false;
        g.pull = 0;
        setPull(0);
      }
    };

    const onStart = (e: TouchEvent) => {
      if (latest.current.refreshing || e.touches.length !== 1 || !atTop()) return;
      gesture.current.startY = e.touches[0].clientY;
    };
    const onMove = (e: TouchEvent) => {
      const g = gesture.current;
      if (g.startY === null) return;
      if (e.touches.length !== 1) {
        stop();
        return;
      }
      const dy = e.touches[0].clientY - g.startY;
      if (!g.pulling && (dy < SLOP || !atTop())) {
        // Scrolling the list up, or not at its top: not a pull.
        if (dy < 0 || !atTop()) g.startY = null;
        return;
      }
      g.pulling = true;
      g.pull = Math.max(0, Math.min(MAX_PULL, (dy - SLOP) * RESISTANCE));
      setPull(g.pull);
      // The page itself does not move or bounce while pulled.
      if (e.cancelable) e.preventDefault();
    };
    const onEnd = () => {
      const g = gesture.current;
      if (g.pulling) {
        g.pulledAt = Date.now();
        if (g.pull >= THRESHOLD) latest.current.onRefresh?.();
      }
      stop();
    };
    // A pull that ends on a button does not press it too.
    const onClick = (e: MouseEvent) => {
      if (Date.now() - gesture.current.pulledAt < 400) {
        e.preventDefault();
        e.stopPropagation();
      }
    };

    node.addEventListener('touchstart', onStart, { passive: true });
    node.addEventListener('touchmove', onMove, { passive: false });
    node.addEventListener('touchend', onEnd);
    node.addEventListener('touchcancel', onEnd);
    node.addEventListener('click', onClick, true);
    return () => {
      node.removeEventListener('touchstart', onStart);
      node.removeEventListener('touchmove', onMove);
      node.removeEventListener('touchend', onEnd);
      node.removeEventListener('touchcancel', onEnd);
      node.removeEventListener('click', onClick, true);
    };
  }, [enabled]);

  const flat = (StyleSheet.flatten(style) || {}) as Record<string, any>;
  const outer = Object.fromEntries(Object.entries(flat).filter(([key]) => LAYOUT_KEYS.has(key)));
  const ready = pull >= THRESHOLD;
  const tint = tintColor || COLORS.primary;
  const showing = refreshing || pull > 0;

  return (
    <View ref={wrapRef} style={[styles.wrap, outer]}>
      <View ref={contentRef} style={[styles.content, pull > 0 && { transform: [{ translateY: pull }] }]}>
        {children}
      </View>
      {showing && (
        <View
          pointerEvents="none"
          style={[styles.indicator, { transform: [{ translateY: pull > 0 ? pull - 46 : 10 }] }]}
          accessibilityLiveRegion="polite"
          accessibilityLabel={refreshing ? 'refreshing' : undefined}
        >
          <View style={[styles.bubble, ready && { borderColor: tint }]}>
            {refreshing ? (
              <ActivityIndicator size="small" color={tint} />
            ) : (
              <Ionicons
                name="refresh"
                size={20}
                color={ready ? tint : COLORS.textSecondary}
                style={{ transform: [{ rotate: `${Math.round(Math.min(1, pull / THRESHOLD) * 270)}deg` }] }}
              />
            )}
          </View>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { flexGrow: 1, flexShrink: 1, minHeight: 0, position: 'relative', overflow: 'hidden' },
  content: { flexGrow: 1, flexShrink: 1, minHeight: 0 },
  indicator: { position: 'absolute', top: 0, left: 0, right: 0, alignItems: 'center', zIndex: 20 },
  bubble: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: COLORS.surface,
    borderWidth: 1,
    borderColor: COLORS.border,
    shadowColor: '#000',
    shadowOpacity: 0.35,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 3 },
    elevation: 6,
  },
});
