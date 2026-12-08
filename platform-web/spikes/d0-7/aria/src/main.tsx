import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { I18nProvider } from 'react-aria-components';
import { App } from './App';
import { readDir } from '../../shared/data';
import '../../shared/base.css';
import './app.css';

// React Aria derives direction from the locale; an RTL locale is the only way to get RTL.
const dir = readDir();
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <I18nProvider locale={dir === 'rtl' ? 'ar-EG' : 'en-US'}>
      <App />
    </I18nProvider>
  </StrictMode>,
);
