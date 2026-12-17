// Sample LUXDrive app panel: browse the projects you can access, preview a file with a LUXDrive viewer, and
// open LUXDrive pages in the host. Shows the three halves of @luxdrive/embed:
//   connectPanel   who is looking, theme and language (never a token)
//   startSignIn / completeSignIn   the user's own OAuth consent (PKCE) -> a token for /api/v1
//   mountViewer    a LUXDrive viewer that reads with that token
import { completeSignIn, connectPanel, mountViewer, startSignIn, viewerKindFor } from '/vendor/embed.js'

// Ask only for what the panel uses. cad.read is for the drawing viewer.
const SCOPES = 'projects.read files.read cad.read'

const STRINGS = {
  en: {
    title: 'Project Browser',
    signInIntro: 'Allow this panel to read your LUXDrive projects. It only sees what you can already open.',
    signIn: 'Sign in with LUXDrive',
    signOut: 'Sign out',
    openContent: 'Open Content',
    projects: 'Projects',
    name: 'Name',
    version: 'Version',
    size: 'Size',
    updated: 'Updated',
    pickFile: 'Select a file to preview it.',
    noPreview: 'No LUXDrive viewer for this file type.',
    empty: 'This folder is empty.',
    noProjects: 'You cannot access any project.',
    loading: 'Loading…',
    popupBlocked: 'The sign-in window was blocked. Allow pop-ups for this page and try again.',
    cancelled: 'Sign-in was cancelled.',
    expired: 'Your session with this panel ended. Sign in again.',
    standalone: 'Running outside LUXDrive (no panel context).',
    readOnly: 'read-only',
  },
  ko: {
    title: '프로젝트 탐색기',
    signInIntro: '이 패널이 LUXDrive 프로젝트를 읽도록 허용하세요. 이미 열 수 있는 항목만 볼 수 있습니다.',
    signIn: 'LUXDrive로 로그인',
    signOut: '로그아웃',
    openContent: '콘텐츠 열기',
    projects: '프로젝트',
    name: '이름',
    version: '버전',
    size: '크기',
    updated: '수정일',
    pickFile: '미리 볼 파일을 선택하세요.',
    noPreview: '이 파일 형식에는 LUXDrive 뷰어가 없습니다.',
    empty: '빈 폴더입니다.',
    noProjects: '접근할 수 있는 프로젝트가 없습니다.',
    loading: '불러오는 중…',
    popupBlocked: '로그인 창이 차단되었습니다. 이 페이지의 팝업을 허용한 뒤 다시 시도하세요.',
    cancelled: '로그인이 취소되었습니다.',
    expired: '이 패널의 세션이 끝났습니다. 다시 로그인하세요.',
    standalone: 'LUXDrive 밖에서 실행 중입니다(패널 컨텍스트 없음).',
    readOnly: '읽기 전용',
  },
}

const config = await (await fetch('/config.json')).json()
const $ = (id) => document.getElementById(id)

const state = {
  context: null,
  locale: navigator.language,
  token: null, // in memory only: it lasts an hour, then the user signs in again
  path: [], // [{ id, name }] from the project root down to the open folder
  viewer: null,
}

const t = (key) => (state.locale.toLowerCase().startsWith('ko') ? STRINGS.ko : STRINGS.en)[key]

// ------------------------------------------------------------------ panel context

const panel = connectPanel({ luxdriveOrigin: config.luxdriveOrigin })

function applyContext(context) {
  state.context = context
  state.locale = context.locale
  document.documentElement.dataset.theme = context.theme
  $('who').textContent = context.displayName
  render()
}

panel.onContext(applyContext)
if (panel.embedded) {
  $('open-content').hidden = false
  panel.ready().catch((error) => showStatus(error.message))
} else {
  showStatus(t('standalone'))
}

$('open-content').addEventListener('click', () => panel.navigate('/content'))

// ------------------------------------------------------------------ sign-in (popup, PKCE)

// The panel is framed by LUXDrive, so the consent page opens in a popup on LUXDrive's origin (where the user is
// already signed in). callback.js posts the redirect back here; the verifier never leaves this window.
async function signIn() {
  const clientId = state.context?.clientId || config.clientId
  // Open synchronously inside the click, or the browser blocks the popup.
  const popup = window.open('about:blank', 'luxdrive-sign-in', 'popup,width=520,height=720')
  if (!popup) return showStatus(t('popupBlocked'))

  try {
    popup.location.href = await startSignIn({
      luxdriveOrigin: config.luxdriveOrigin,
      clientId,
      redirectUri: `${location.origin}/callback.html`,
      scope: SCOPES,
    })
    const callbackUrl = await waitForCallback(popup)
    state.token = await completeSignIn({ luxdriveOrigin: config.luxdriveOrigin, callbackUrl })
    showStatus(null)
    await loadProjects()
  } catch (error) {
    popup.close()
    showStatus(error.message)
  }
}

function waitForCallback(popup) {
  return new Promise((resolve, reject) => {
    const done = () => {
      window.removeEventListener('message', onMessage)
      clearInterval(closedPoll)
    }
    const onMessage = (event) => {
      if (event.origin !== location.origin || event.source !== popup) return
      if (event.data?.type !== 'panel-sample.sign-in-callback') return
      done()
      resolve(event.data.url)
    }
    const closedPoll = setInterval(() => {
      if (popup.closed) {
        done()
        reject(new Error(t('cancelled')))
      }
    }, 500)
    window.addEventListener('message', onMessage)
  })
}

function signOut() {
  state.token = null
  state.path = []
  closeViewer()
  render()
}

$('sign-in').addEventListener('click', signIn)
$('sign-out').addEventListener('click', signOut)

// ------------------------------------------------------------------ API

async function api(path) {
  const response = await fetch(`${config.luxdriveOrigin}/api/v1${path}`, {
    headers: { Authorization: `Bearer ${state.token.accessToken}` },
  })
  if (response.status === 401) {
    signOut()
    throw new Error(t('expired'))
  }
  if (!response.ok) {
    // Errors are ProblemDetails with a stable code.
    const problem = await response.json().catch(() => ({}))
    throw new Error(`${problem.code ?? response.status}: ${problem.detail ?? problem.title ?? ''}`)
  }
  return response.json()
}

async function loadProjects() {
  render()
  const list = $('project-list')
  list.replaceChildren(item(t('loading'), 'muted'))
  try {
    const projects = await api('/projects')
    if (projects.length === 0) return list.replaceChildren(item(t('noProjects'), 'muted'))
    list.replaceChildren(
      ...projects.map((project) => {
        const li = item(project.name)
        if (project.readOnly) li.append(badge(t('readOnly')))
        li.tabIndex = 0
        li.addEventListener('click', () => openProject(project, li))
        li.addEventListener('keydown', (e) => e.key === 'Enter' && openProject(project, li))
        return li
      })
    )
  } catch (error) {
    showStatus(error.message)
  }
}

async function openProject(project, li) {
  for (const other of $('project-list').children) other.classList.toggle('active', other === li)
  try {
    const root = await api(`/projects/${project.projectId}/root`)
    state.path = [{ id: root.rootNodeId, name: root.name }]
    await loadFolder()
  } catch (error) {
    showStatus(error.message)
  }
}

async function loadFolder() {
  const folder = state.path.at(-1)
  renderBreadcrumb()
  const rows = $('file-rows')
  rows.replaceChildren(row([t('loading')], 'muted'))
  try {
    const children = await api(`/nodes/${folder.id}/children`)
    if (children.length === 0) return rows.replaceChildren(row([t('empty')], 'muted'))
    rows.replaceChildren(...children.map(childRow))
  } catch (error) {
    rows.replaceChildren()
    showStatus(error.message)
  }
}

function childRow(child) {
  // DOCUMENT is a file; PHYSICAL_FOLDER, WORKSPACE and VIRTUAL_VIEW are folders.
  const isFolder = child.type !== 'DOCUMENT'
  const tr = row([
    `${isFolder ? '📁' : '📄'} ${child.name}`,
    isFolder ? '' : `v${child.versionNo ?? ''}`,
    isFolder ? '' : formatSize(child.size),
    child.updatedAt ? new Date(child.updatedAt).toLocaleString(state.locale) : '',
  ])
  tr.tabIndex = 0
  const open = () => (isFolder ? enterFolder(child) : preview(child, tr))
  tr.addEventListener('click', open)
  tr.addEventListener('keydown', (e) => e.key === 'Enter' && open())
  return tr
}

function enterFolder(child) {
  state.path.push({ id: child.id, name: child.name })
  void loadFolder()
}

// ------------------------------------------------------------------ preview

function preview(child, tr) {
  for (const other of $('file-rows').children) other.classList.toggle('active', other === tr)
  closeViewer()
  $('preview-title').textContent = child.name
  if (!child.versionId || !viewerKindFor(child.name)) {
    $('viewer').replaceChildren(item(t('noPreview'), 'muted'))
    return
  }
  // The viewer runs on LUXDrive's origin and asks this page for the token over postMessage.
  state.viewer = mountViewer({
    luxdriveOrigin: config.luxdriveOrigin,
    container: $('viewer'),
    versionId: child.versionId,
    documentId: child.documentId,
    name: child.name,
    getAccessToken: () => state.token?.accessToken ?? '',
  })
}

function closeViewer() {
  state.viewer?.destroy()
  state.viewer = null
  $('viewer').replaceChildren()
  $('preview-title').textContent = t('pickFile')
}

// ------------------------------------------------------------------ rendering

function render() {
  document.documentElement.lang = state.locale
  for (const el of document.querySelectorAll('[data-i18n]')) {
    if (el.id !== 'preview-title' || !state.viewer) el.textContent = t(el.dataset.i18n)
  }
  const signedIn = state.token !== null
  $('signed-out').hidden = signedIn
  $('signed-in').hidden = !signedIn
  $('sign-out').hidden = !signedIn
}

function renderBreadcrumb() {
  $('breadcrumb').replaceChildren(
    ...state.path.map((folder, index) => {
      const li = document.createElement('li')
      const last = index === state.path.length - 1
      if (last) {
        li.textContent = folder.name
      } else {
        const button = document.createElement('button')
        button.type = 'button'
        button.className = 'link'
        button.textContent = folder.name
        button.addEventListener('click', () => {
          state.path = state.path.slice(0, index + 1)
          void loadFolder()
        })
        li.append(button)
      }
      return li
    })
  )
}

function showStatus(text) {
  $('status').hidden = !text
  $('status').textContent = text ?? ''
}

function item(text, className) {
  const li = document.createElement('li')
  li.textContent = text
  if (className) li.className = className
  return li
}

function badge(text) {
  const span = document.createElement('span')
  span.className = 'badge'
  span.textContent = text
  return span
}

function row(cells, className) {
  const tr = document.createElement('tr')
  if (className) tr.className = className
  for (const text of cells) {
    const td = document.createElement('td')
    td.textContent = text
    tr.append(td)
  }
  if (cells.length === 1) tr.firstChild.colSpan = 4
  return tr
}

function formatSize(bytes) {
  if (bytes == null) return ''
  const units = ['B', 'KB', 'MB', 'GB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit++
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`
}

render()
