import { FieldRow, type FieldDef, useConfigValue } from '../fields'

/** A phrase is a real detection input for Sherpa. The other engines require a
 * matching model or keyword, so the UI identifies the phrase as a label. */
export const WakeSettings = () => {
  const { value: enabled } = useConfigValue('wake_word.enabled')
  const { value: provider } = useConfigValue('wake_word.provider')
  const { value: capture } = useConfigValue('wake_word.capture')
  const fields: FieldDef[] = [
    {
      key: 'wake_word.enabled',
      kind: 'switch',
      label: 'composer.wakeWordLabel',
      description: {
        literal:
          'Listen in the active chat. Detection runs on the Hermes host, which receives the microphone audio.',
      },
    },
  ]
  if (enabled) {
    fields.push(
      {
        key: 'wake_word.provider',
        kind: 'select',
        label: { literal: 'Wake word detector' },
        options: [
          { value: 'auto', label: { literal: 'Automatic' } },
          { value: 'openwakeword', label: { literal: 'OpenWakeWord' } },
          { value: 'sherpa', label: { literal: 'Sherpa' } },
          { value: 'porcupine', label: { literal: 'Porcupine' } },
        ],
      },
      {
        key: 'wake_word.phrase',
        kind: 'text',
        label: { literal: 'Wake phrase' },
        description: {
          literal: 'Sherpa listens for these words. Other detectors use this as a display label.',
        },
      },
    )
    if (provider === 'sherpa') {
      fields.push(
        {
          key: 'wake_word.sherpa.model_dir',
          kind: 'text',
          label: { literal: 'Sherpa model folder' },
          description: { literal: 'Leave blank to download the English keyword model on first use.' },
        },
        {
          key: 'wake_word.profile_routing',
          kind: 'switch',
          label: { literal: 'Listen for other profiles’ wake phrases' },
        },
      )
    } else if (provider === 'porcupine') {
      fields.push({
        key: 'wake_word.porcupine.keyword',
        kind: 'text',
        label: { literal: 'Porcupine keyword' },
        description: {
          literal: 'Use a built-in keyword or a .ppn file. Add PORCUPINE_ACCESS_KEY to this profile.',
        },
      })
    } else {
      fields.push(
        {
          key: 'wake_word.openwakeword.model',
          kind: 'text',
          label: { literal: 'OpenWakeWord model' },
          description: { literal: 'Use hey_hermes for the bundled model or enter a .tflite file path.' },
        },
        {
          key: 'wake_word.confirmation_frames',
          kind: 'number',
          label: { literal: 'Confirmation frames' },
          description: { literal: 'Require 1 to 10 consecutive matches to reduce false starts.' },
        },
      )
    }
    fields.push(
      {
        key: 'wake_word.sensitivity',
        kind: 'number',
        label: { literal: 'Wake threshold' },
        description: { literal: 'Set a value from 0 to 1. Higher values require a closer match.' },
      },
      {
        key: 'wake_word.capture',
        kind: 'select',
        label: { literal: 'Microphone location' },
        options: [
          { value: 'auto', label: { literal: 'Automatic' } },
          { value: 'client', label: { literal: 'This computer' } },
          { value: 'local', label: { literal: 'Hermes host' } },
        ],
      },
      {
        key: 'wake_word.surface',
        kind: 'select',
        label: { literal: 'Listen in' },
        options: [
          { value: 'auto', label: { literal: 'First available app' } },
          { value: 'gui', label: { literal: 'Desktop' } },
          { value: 'cli', label: { literal: 'CLI' } },
          { value: 'tui', label: { literal: 'TUI' } },
        ],
      },
      {
        key: 'wake_word.start_new_session',
        kind: 'switch',
        label: { literal: 'Start a fresh chat on wake' },
      },
    )
    if (capture === 'local')
      fields.push({
        key: 'wake_word.input_device',
        kind: 'text',
        label: { literal: 'Host input device name' },
      })
  }
  return fields.map(field => <FieldRow key={field.key} field={field} />)
}
