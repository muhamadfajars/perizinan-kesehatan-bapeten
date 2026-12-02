import '@fontsource/dm-sans/400.css';
import '@fontsource/dm-sans/500.css';
import '@fontsource/plus-jakarta-sans/700.css';
import '@fontsource/plus-jakarta-sans/800.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import DevApp from './DevApp';
import './styles/index.css';
import './styles/dev.css';

createRoot(document.getElementById('dev-root')!).render(
  <StrictMode>
    <DevApp />
  </StrictMode>,
);
