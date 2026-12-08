import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { DirectionProvider } from '@base-ui/react/direction-provider';
import { CSPProvider } from '@base-ui/react/csp-provider';
import { App } from './App';
import { readDir } from '../../shared/data';
import '../../shared/base.css';
import './app.css';

declare const __CSP_FALLBACK__: boolean;

const dir = readDir();
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <CSPProvider disableStyleElements={__CSP_FALLBACK__}>
      <DirectionProvider direction={dir}>
        <App />
      </DirectionProvider>
    </CSPProvider>
  </StrictMode>,
);
