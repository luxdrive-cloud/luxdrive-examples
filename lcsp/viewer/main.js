// Shows public/drawing.lcsp with the Viewer SDK. The license file is checked in the browser before anything is read.
import { createViewer } from '@luxdrive/lcsp-viewer'

const viewer = await createViewer(document.getElementById('drawing'), {
  // Any URL that answers HTTP Range requests: the viewer downloads only the tiles the current view needs.
  source: { url: '/drawing.lcsp' },
  license: await (await fetch('/viewer.luxdrive.license')).text(),
  onPick: (pick) => {
    document.getElementById('pick').textContent = pick ? `layer ${pick.layer}, handle ${pick.handle}` : ''
  },
})

const select = document.getElementById('layouts')
for (const layout of viewer.layouts) {
  select.add(new Option(layout.isModelSpace ? `${layout.name} (model)` : layout.name, String(layout.index)))
}
select.value = String(viewer.layout)
select.addEventListener('change', () => { viewer.layout = Number(select.value) })
document.getElementById('fit').addEventListener('click', () => viewer.fit())
