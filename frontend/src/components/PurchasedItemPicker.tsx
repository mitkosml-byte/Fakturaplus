import React, { useEffect, useRef, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet, StyleProp, TextStyle } from 'react-native';
import { format } from 'date-fns/format';
import { parseISO } from 'date-fns/parseISO';
import { api } from '../services/api';
import type { PurchaseItem } from '../types';
import { useTranslation } from '../i18n';
import { COLORS } from '../theme/colors';
import { formatMoney } from '../utils/money';

type Props = {
  value: string;
  onChangeText: (text: string) => void;
  onPick: (item: PurchaseItem) => void;
  placeholder?: string;
  accessibilityLabel?: string;
  inputStyle?: StyleProp<TextStyle>;
};

// "брашно тип 500" as "Брашно тип 500": the program keeps bought items in lower case.
export function itemTitle(name: string): string {
  return name ? name.charAt(0).toUpperCase() + name.slice(1) : name;
}

/** A field that offers, as it is typed, the items the business bought on
 * its supplier invoices - each with its last purchase price (without VAT),
 * supplier and date - so a form takes the item, its unit and its price from
 * what was bought instead of having them typed again. Anything else can
 * still be typed. */
export function PurchasedItemPicker({ value, onChangeText, onPick, placeholder, accessibilityLabel, inputStyle }: Props) {
  const { t, dateLocale } = useTranslation();
  const [found, setFound] = useState<PurchaseItem[]>([]);
  const [open, setOpen] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    const query = value.trim();
    if (!open || query.length < 2) {
      setFound([]);
      return undefined;
    }
    timer.current = setTimeout(() => {
      api.getPurchaseItems(query).then((items) => setFound(items.slice(0, 6))).catch(() => setFound([]));
    }, 250);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [value, open]);

  const day = (text: string) => {
    try {
      return format(parseISO(text), 'd MMM', { locale: dateLocale });
    } catch {
      return text;
    }
  };

  return (
    <View>
      <TextInput
        style={inputStyle}
        value={value}
        onChangeText={(text) => {
          setOpen(true);
          onChangeText(text);
        }}
        placeholder={placeholder}
        placeholderTextColor={COLORS.textMuted}
        accessibilityLabel={accessibilityLabel}
        maxLength={120}
      />
      {open && found.length > 0 && (
        <View style={styles.list}>
          <Text style={styles.heading}>{t('stock.fromPurchases')}</Text>
          {found.map((item) => (
            <TouchableOpacity
              key={`${item.item_name}|${item.unit || ''}`}
              style={styles.option}
              onPress={() => {
                setOpen(false);
                setFound([]);
                onPick(item);
              }}
              accessibilityRole="button"
            >
              <Text style={styles.name} numberOfLines={1}>{itemTitle(item.item_name)}</Text>
              <Text style={styles.meta} numberOfLines={1}>
                {formatMoney(item.unit_price)}{item.unit ? ` / ${item.unit}` : ''}
                {item.supplier ? ` · ${item.supplier}` : ''}
                {item.date ? ` · ${day(item.date)}` : ''}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  list: {
    marginTop: 6,
    backgroundColor: COLORS.background,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: COLORS.border,
    overflow: 'hidden',
  },
  heading: { color: COLORS.textMuted, fontSize: 11, paddingHorizontal: 12, paddingTop: 8, paddingBottom: 2 },
  option: { paddingHorizontal: 12, paddingVertical: 9, borderTopWidth: 1, borderTopColor: COLORS.border },
  name: { color: 'white', fontSize: 14, fontWeight: '600' },
  meta: { color: COLORS.textSecondary, fontSize: 12, marginTop: 2 },
});
