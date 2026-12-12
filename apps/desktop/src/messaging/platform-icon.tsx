import {
  IconBrandDiscord,
  IconBrandSlack,
  IconBrandTelegram,
  IconBrandWhatsapp,
  IconMail,
  IconMessageCircle,
  IconMessages,
  IconPhone,
} from '@tabler/icons-react'

const icons: Readonly<Record<string, typeof IconMail>> = {
  telegram: IconBrandTelegram,
  slack: IconBrandSlack,
  discord: IconBrandDiscord,
  whatsapp: IconBrandWhatsapp,
  whatsapp_cloud: IconBrandWhatsapp,
  email: IconMail,
  sms: IconPhone,
  signal: IconMessageCircle,
}

export const PlatformIcon = ({ platform, size }: { readonly platform: string; readonly size: number }) => {
  const Icon = Object.hasOwn(icons, platform) ? (icons[platform] ?? IconMessages) : IconMessages
  return <Icon aria-hidden size={size} />
}
