import { CSSProperties, ReactNode, useState } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { Layout as AntLayout, Grid, Modal, Radio, Drawer, Button, Tooltip } from 'antd'
import { VideoCameraOutlined, UnorderedListOutlined, BarChartOutlined,
  DeleteOutlined, SettingOutlined, MenuOutlined, MenuFoldOutlined, MenuUnfoldOutlined } from '@ant-design/icons'
import HaIndicator from './HaIndicator'
import ThemeToggle from './ThemeToggle'
import Clock from './Clock'
import { useStore } from '../store/useStore'
import { getAllViolations, toViolationRows } from '../services/violations'
import toast from 'react-hot-toast'
import './SideNav.css'

const pages = [
  { path: '/giam-sat', icon: <VideoCameraOutlined />, label: 'Giám sát trực tiếp' },
  { path: '/vi-pham', icon: <UnorderedListOutlined />, label: 'Danh sách' },
  { path: '/bao-cao', icon: <BarChartOutlined />, label: 'Báo cáo' },
  { path: '/cau-hinh', icon: <SettingOutlined />, label: 'Cấu hình' },
]

export default function Layout({ children }: { children: ReactNode }) {
  const { search, pathname } = useLocation()
  const screens = Grid.useBreakpoint()
  const mobile = !screens.md
  const [open, setOpen] = useState(false)
  const [compact, setCompact] = useState(true)
  const [hover, setHover] = useState<number | null>(null)
  const [cleanup, setCleanup] = useState(false)
  const [scope, setScope] = useState<'pending' | 'all'>('pending')
  function requestCleanup() {
    setCleanup(false)
    const refresh = async () => {
      try {
        const rows = toViolationRows(await getAllViolations())
        useStore.getState().setViolations(rows)
      } catch {
        toast.error('Chưa cập nhật được hồ sơ. Hãy bấm Làm mới trong Danh sách.')
      }
    }
    window.addEventListener('focus', refresh, { once: true })
    window.setTimeout(() => window.removeEventListener('focus', refresh), 180000)
    window.location.href = 'pbl5-cleanup://' + scope
  }
  const active = pages.findIndex(page => page.path === pathname)
  const folded = !mobile && compact
  const edge = new URLSearchParams(search).get('edge') === '1'
  const nav = (
    <nav className="traffic-nav" aria-label="Điều hướng chính"
      style={{ '--active': Math.max(active, 0), '--hover': hover ?? Math.max(active, 0) } as CSSProperties}
      onMouseLeave={() => setHover(null)} onBlur={() => setHover(null)}>
      {folded && (
        <svg className="traffic-contour" viewBox="0 0 94 408" aria-hidden="true">
          <rect width="62" height="408" rx="31" />
          <path className="traffic-bump" d="M55 0 H62 C62 24 91 21 91 51 S62 78 62 102 H55Z" />
          <path className="traffic-hint" opacity={hover != null && hover !== active ? 1 : 0}
            d="M55 0 H62 C62 25 74 27 74 51 S62 77 62 102 H55Z" />
        </svg>
      )}
      {active >= 0 && <span className="traffic-marker" aria-hidden="true" />}
      {pages.map(({ path, icon, label }, index) => (
        <Tooltip key={path} title={folded ? label : null} placement="right">
          <NavLink to={path + (edge ? '?edge=1' : '')} aria-label={label}
            onMouseEnter={() => setHover(index)} onFocus={() => setHover(index)}
            onClick={() => { setHover(null); setOpen(false) }}>
            <span className="traffic-icon">{icon}</span>{!folded && <span>{label}</span>}
          </NavLink>
        </Tooltip>
      ))}
      <Tooltip title={folded ? 'Xóa hồ sơ' : null} placement="right">
        <button type="button" className="traffic-trash" aria-label="Xóa hồ sơ"
          onMouseEnter={() => setHover(pages.length)} onFocus={() => setHover(pages.length)}
          onClick={() => { setOpen(false); setHover(null); setScope('pending'); setCleanup(true) }}>
          <span className="traffic-icon"><DeleteOutlined /></span>{!folded && 'Xóa hồ sơ'}
        </button>
      </Tooltip>
    </nav>
  )
  const toggleLabel = folded ? 'Mở rộng menu' : 'Thu gọn menu'
  return (
    <AntLayout className="traffic-shell">
      <Modal open={cleanup} title="Xóa hồ sơ" onCancel={() => setCleanup(false)}
        onOk={requestCleanup} okText="Tiếp tục" cancelText="Hủy" okButtonProps={{ danger: true }}>
        <p>Áp dụng cho tất cả camera trên cả hai máy. Video nguồn và cấu hình được giữ nguyên.</p>
        <Radio.Group value={scope} onChange={e => setScope(e.target.value)} style={{ display: 'grid', gap: 12 }}>
          <Radio value="pending">Chỉ xóa hồ sơ chờ duyệt</Radio>
          <Radio value="all">Xóa tất cả, kể cả đã xác nhận và bỏ qua</Radio>
        </Radio.Group>
        <p>Trên Máy 1 hoặc Máy 2, chọn mở Dọn hồ sơ PBL5 để kiểm tra số lượng và xác nhận xóa vĩnh viễn.</p>
      </Modal>
      {mobile ? (
        <Drawer title="Điều hướng" open={open} onClose={() => setOpen(false)}
          placement="left" width={260} styles={{ body: { padding: 0 } }}>
          {nav}
        </Drawer>
      ) : (
        <aside className={'traffic-sidebar' + (folded ? ' folded' : '')}>
          <Link className="traffic-logo" to={edge ? '/giam-sat?edge=1' : '/giam-sat'} aria-label="Trang giám sát">
            <img src="/logo.png" alt="Bách khoa Đà Nẵng" />
          </Link>
          {nav}
        </aside>
      )}
      <AntLayout style={{ minWidth: 0 }}>
        <AntLayout.Header className="traffic-top">
          <Button type="text" aria-label={mobile ? 'Mở menu' : toggleLabel}
            title={mobile ? 'Mở menu' : toggleLabel} aria-expanded={mobile ? open : !folded}
            icon={mobile ? <MenuOutlined /> : folded ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => { setHover(null); mobile ? setOpen(true) : setCompact(!folded) }} />
          <strong>{pages.find(p => p.path === pathname)?.label}</strong>
          <div className="traffic-tools">
            <HaIndicator />
            <Clock />
            <ThemeToggle />
          </div>
        </AntLayout.Header>
        <AntLayout.Content>
          <div className="app-container">{children}</div>
        </AntLayout.Content>
      </AntLayout>
    </AntLayout>
  )
}
