import { createContext } from 'react'

/** True inside a dashboard widget: panels drop their own card (the widget is the card) and step their headings down one level. */
export const EmbeddedPanelContext = createContext(false)
