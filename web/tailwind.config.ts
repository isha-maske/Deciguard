import type { Config } from 'tailwindcss'
import typography from '@tailwindcss/typography'

/**
 * Project-wide theme.
 *
 * Convention: prefer the semantic names below over raw Tailwind utilities
 * (text-gray-500, bg-blue-600, etc.) inside the app. Raw utilities are fine
 * for one-offs; once a pattern repeats 3+ places, promote it here.
 *
 * - primary       — interactive accent (links, primary buttons)
 * - ink           — body text + variants for de-emphasized content
 * - surface       — page/card backgrounds
 * - border        — dividers and outlines
 * - danger / warn — destructive actions and cautions
 * - tier          — visibility tiers; see the note below
 * - state         — work-item status
 *
 * **Colour carries meaning here, so it is rationed.** The chrome — nav,
 * cards, buttons, links — is indigo and slate and nothing else. Hue is
 * reserved for the two things a reader must never misread:
 *
 *   tier    client < internal < restricted, rendered as emerald < slate <
 *           amber. Rising heat for rising restriction, and `internal` is
 *           deliberately the neutral one because it is the default: a screen
 *           full of internal decisions should look calm, and the eye should
 *           go to the amber.
 *   state   a work item's status.
 *
 * Tier badges are outlined and status chips are filled, so the two never read
 * as the same kind of label even where their colours are close. Neither is
 * ever the only signal — every tier badge carries its word, because a reader
 * with colour-vision deficiency must not be the one who misjudges whether
 * something is restricted.
 */
const config: Config = {
  content: [
    './app/**/*.{js,ts,jsx,tsx,mdx}',
    './components/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    extend: {
      colors: {
        primary: {
          DEFAULT: '#4f46e5', // indigo-600
          hover: '#4338ca',
          muted: '#eef2ff',
          ring: '#c7d2fe',
        },
        ink: {
          DEFAULT: '#0f172a', // slate-900
          soft: '#334155',    // slate-700
          muted: '#64748b',   // slate-500
          faint: '#94a3b8',   // slate-400
          inverse: '#ffffff',
        },
        surface: {
          DEFAULT: '#ffffff',
          muted: '#f8fafc',   // slate-50
          raised: '#ffffff',
          subtle: '#f1f5f9',  // slate-100
          sunken: '#e2e8f0',  // slate-200
        },
        border: {
          DEFAULT: '#e2e8f0', // slate-200
          strong: '#cbd5e1',  // slate-300
          focus: '#4f46e5',
        },
        danger: {
          DEFAULT: '#dc2626',
          hover: '#b91c1c',
          muted: '#fee2e2',
        },
        warn: {
          DEFAULT: '#b45309',
          muted: '#fef3c7',
        },
        ok: {
          DEFAULT: '#047857',
          muted: '#d1fae5',
        },
        tier: {
          client: '#047857',
          'client-muted': '#ecfdf5',
          'client-line': '#6ee7b7',
          internal: '#475569',
          'internal-muted': '#f1f5f9',
          'internal-line': '#cbd5e1',
          restricted: '#b45309',
          'restricted-muted': '#fffbeb',
          'restricted-line': '#fcd34d',
        },
        state: {
          todo: '#64748b',
          progress: '#4f46e5',
          blocked: '#e11d48',
          done: '#047857',
        },
      },
      borderRadius: {
        xl: '0.75rem',
        '2xl': '1rem',
      },
      boxShadow: {
        card: '0 1px 2px 0 rgb(15 23 42 / 0.04), 0 1px 3px 0 rgb(15 23 42 / 0.06)',
        lift: '0 4px 12px -2px rgb(15 23 42 / 0.08), 0 2px 6px -2px rgb(15 23 42 / 0.05)',
      },
      fontSize: {
        '2xs': ['0.6875rem', { lineHeight: '1rem' }],
      },
    },
  },
  plugins: [typography],
}
export default config
