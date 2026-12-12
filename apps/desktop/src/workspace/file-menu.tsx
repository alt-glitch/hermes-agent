import { ContextMenu } from 'radix-ui'
import { useServices } from '../app/services'
import { relativePath } from './file-refs'

/** File and Review trees share the same native paths and platform labels. */
export const PathMenu = ({
  cwd,
  path,
  present = true,
}: {
  readonly cwd: string
  readonly path: string
  readonly present?: boolean
}) => {
  const { bridge, t } = useServices()
  const relative = relativePath(cwd, path)
  const reveal =
    bridge.boot.platform === 'darwin'
      ? 'fileMenu.revealFinder'
      : bridge.boot.platform === 'win32'
        ? 'fileMenu.revealExplorer'
        : 'fileMenu.revealFileManager'
  return (
    <>
      <ContextMenu.Item
        className="menu-item"
        onSelect={() => bridge.send('clipboard.writeText', { text: path })}
      >
        {t.t('fileMenu.copyPath')}
      </ContextMenu.Item>
      {relative !== path && (
        <ContextMenu.Item
          className="menu-item"
          onSelect={() => bridge.send('clipboard.writeText', { text: relative })}
        >
          {t.t('fileMenu.copyRelativePath')}
        </ContextMenu.Item>
      )}
      {present && (
        <ContextMenu.Item className="menu-item" onSelect={() => bridge.send('shell.reveal', { path })}>
          {t.t(reveal)}
        </ContextMenu.Item>
      )}
    </>
  )
}
