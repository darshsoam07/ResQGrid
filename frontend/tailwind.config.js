/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        ink: {
          page: '#f5f7fa',
          card: '#ffffff',
          raised: '#eceff4',
          primary: '#111827',
          secondary: '#4b5565',
          muted: '#6b7487',
          hairline: '#11182714',
        },
        night: {
          DEFAULT: '#0b0d14',
          raised: '#11141c',
          step: '#1a1e28',
          text: '#eef0f5',
          secondary: '#a3a9b8',
          muted: '#7a8296',
          hairline: '#eef0f514',
        },
        signal: {
          DEFAULT: '#b91c1c',
          hover: '#991b1b',
        },
        positive: '#16a34a',
        negative: '#dc2626',
        warning: '#b45309',
        info: '#1d4ed8',
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', 'ui-sans-system', 'system-ui', 'sans-serif'],
        mono: ['"IBM Plex Mono"', 'ui-monospace', 'monospace'],
      },
      borderRadius: {
        control: '8px',
        card: '12px',
        panel: '16px',
      },
      boxShadow: {
        card: '0 1px 2px rgba(0, 0, 0, 0.05)',
      },
      transitionTimingFunction: {
        out: 'cubic-bezier(0.22, 1, 0.36, 1)',
      },
      maxWidth: {
        app: '1200px',
      },
    },
  },
  plugins: [],
}
