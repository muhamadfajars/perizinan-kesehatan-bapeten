import {
  Activity,
  FileText,
  FolderOpen,
  HardDriveUpload,
  Home,
  LayoutDashboard,
  LoaderCircle,
  X,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useModalDialog } from '../hooks/useModalDialog';
import bapetenLogo from '../assets/bapeten-logo.png';
import { PageId } from '../types/workspace';

export const NAV: Array<{ id: PageId; label: string; icon: typeof Home }> = [
  { id: 'ringkasan', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'upload', label: 'Upload Dokumen', icon: HardDriveUpload },
  { id: 'formulir', label: 'Formulir Permohonan', icon: FileText },
  { id: 'matching', label: 'Hasil Matching', icon: Activity },
  { id: 'dokumen', label: 'Dokumen', icon: FolderOpen },
];

export function Brand() {
  return (
    <div className="brand-lockup">
      <img src={bapetenLogo} alt="Logo BAPETEN" className="brand-logo" />
      <div className="brand-text">
        <div className="brand-name">BAPETEN</div>
        <div className="brand-description">Badan Pengawas Tenaga Nuklir</div>
      </div>
    </div>
  );
}

export function Sidebar({
  active,
  navigate,
  open,
  close,
  working,
  collapsed = false,
}: {
  active: PageId;
  navigate: (id: PageId) => void;
  open: boolean;
  close: () => void;
  working: boolean;
  collapsed?: boolean;
}) {
  const [mobile, setMobile] = useState(() => window.matchMedia('(max-width: 720px)').matches);
  const closeRef = useRef(close);
  closeRef.current = close;
  const dialog = useModalDialog(mobile && open);

  useEffect(() => {
    const media = window.matchMedia('(max-width: 720px)');
    const update = () => {
      setMobile(media.matches);
      closeRef.current();
    };
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);

  const content = (
    <>
      {mobile && (
        <button
          className="icon-button mobile-nav-close"
          type="button"
          onClick={close}
          aria-label="Tutup menu"
          autoFocus
        >
          <X size={20} aria-hidden="true" />
        </button>
      )}
      <Brand />
      <div className="sidebar-label">WORKSPACE</div>
      <nav aria-label="Navigasi utama" className="nav-list">
        {NAV.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            className={`nav-link ${active === id ? 'active' : ''}`}
            aria-current={active === id ? 'page' : undefined}
            aria-label={collapsed && !mobile ? label : undefined}
            title={collapsed && !mobile ? label : undefined}
            onClick={() => {
              navigate(id);
              close();
            }}
          >
            <Icon size={19} strokeWidth={1.9} />
            <span className="nav-link-label">{label}</span>
            {id === 'matching' && working && (
              <span className="nav-progress" title="Analisis sedang berjalan">
                <LoaderCircle className="analysis-spinner" size={16} aria-hidden="true" />
                <span className="sr-only"> — Analisis sedang berjalan</span>
              </span>
            )}
            {active === id && <span className="active-marker" />}
          </button>
        ))}
      </nav>
      <div className="sidebar-foot">
        <div className="sidebar-copyright">
          © 2026 BAPETEN · Asisten Evaluator Perizinan
          <br />
          Bidang Kesehatan
        </div>
      </div>
    </>
  );

  return mobile ? (
    <dialog
      id="workspace-navigation"
      ref={dialog}
      className={`sidebar ${open ? 'mobile-open' : ''}`}
      aria-label="Menu navigasi"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;
        const bounds = event.currentTarget.getBoundingClientRect();
        if (
          event.clientX < bounds.left ||
          event.clientX > bounds.right ||
          event.clientY < bounds.top ||
          event.clientY > bounds.bottom
        )
          close();
      }}
    >
      {content}
    </dialog>
  ) : (
    <aside
      id="workspace-navigation"
      className={`sidebar ${collapsed ? 'collapsed' : ''}`}
    >
      {content}
    </aside>
  );
}
