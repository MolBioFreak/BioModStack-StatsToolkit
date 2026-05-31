import { useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { AssayAnalytics } from './components/AssayAnalytics';
import { ThemeContext, THEMES, type ThemeId } from './components/themeContext';
import './index.css';

function StatsToolkitApp() {
  const [theme, setTheme] = useState<ThemeId>('midnight');
  const themeConfig = useMemo(() => THEMES.find((item) => item.id === theme) ?? THEMES[0], [theme]);
  return (
    <ThemeContext.Provider value={{ theme, setTheme, themeConfig }}>
      <AssayAnalytics />
    </ThemeContext.Provider>
  );
}

createRoot(document.getElementById('root')!).render(<StatsToolkitApp />);
