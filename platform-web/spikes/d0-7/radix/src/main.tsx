import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Direction } from 'radix-ui';
import { App } from './App';
import { readDir } from '../../shared/data';
import '../../shared/base.css';
import './app.css';

const dir = readDir();
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Direction.Provider dir={dir}>
      <App />
    </Direction.Provider>
  </StrictMode>,
);
