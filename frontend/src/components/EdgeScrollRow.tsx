import React from 'react';
import { ScrollView, ScrollViewProps } from 'react-native';

type Props = ScrollViewProps & {
  // The side padding of the screen the row sits in. The row steps out of
  // it, to run from one edge of the screen to the other, and keeps the
  // same padding inside: at rest its first chip lines up with everything
  // above and below it.
  inset?: number;
};

/** A row of chips that slides past the edges of the screen, instead of
 * being cut off at the padding around the screen's content. */
export function EdgeScrollRow({ inset = 16, style, contentContainerStyle, children, ...rest }: Props) {
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      {...rest}
      style={[{ marginHorizontal: -inset }, style]}
      contentContainerStyle={[{ paddingHorizontal: inset }, contentContainerStyle]}
    >
      {children}
    </ScrollView>
  );
}
