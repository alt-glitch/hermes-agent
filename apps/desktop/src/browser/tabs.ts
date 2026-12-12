/** Guest URLs, including possible auth parameters, never enter app routes or
 * saved layouts. Each editor keeps its pages across tab switches and first send. */
import { isProfileId, type ProfileId } from '@hermes/desktop-ipc'
import type { ComposerBuffer } from '../composer/buffer'
import { createStore } from '../core/store'
import type { ChatTab } from '../panes/tabs'

export const addressOf = (input:string):string|null=>{
  const text=input.trim()
  if(!text || /[\t\n\r]/.test(text)) return null
  const local=/^(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[::1\])(?::\d+)?(?:[/?#]|$)/i.test(text)
  const hostPort=/^(?:\[[a-f\d:]+\]|[a-z\d.\-]+):\d+(?:[/?#]|$)/i.test(text)
  if(!hostPort && /^[a-z][a-z\d+.\-]*:/i.test(text) && !/^(?:https?|file):\/\//i.test(text)) return null
  const candidate = /^(?:https?|file):\/\//i.test(text) ? text : (local?'http://':'https://')+text
  try{
    const url=new URL(candidate)
    if (url.username || url.password || !['https:','http:','file:'].includes(url.protocol)) return null
    return url.href
  }catch{
    return null
  }
}

export const createPage = (profile:ProfileId, url='',id:string=crypto.randomUUID())=>({
  id,profile,
  location:createStore({url,title:''}),
  popped:createStore(false),
})
export type BrowserPage=ReturnType<typeof createPage>
const createDeck=(profile:ProfileId)=>{
  const first=createPage(profile)
  const state=createStore<{pages:readonly BrowserPage[];active:BrowserPage}>({pages:[first],active:first})
  const select=(active:BrowserPage)=>state.update(old=>({...old,active}))
  const add=(url='')=>{
    const active=createPage(profile,url)
    state.update(({pages})=>({pages:[...pages,active],active}))
  }
  const remove=(target:BrowserPage)=>{
    const current=state.get()
    const pages=current.pages.filter(page=>page!==target)
    const active=current.active===target?(pages[current.pages.indexOf(target)]??pages.at(-1)):current.active
    if(active) state.set({pages,active})
    else {
      const empty=createPage(profile)
      state.set({pages:[empty],active:empty})
    }
  }
  return {state,select,add,remove}
}
export type BrowserDeck=ReturnType<typeof createDeck>

export const createBrowserTabs=()=>{
  const decks=new WeakMap<ComposerBuffer,BrowserDeck>()
  const forChat=(tab:ChatTab, open:boolean)=>{
    const existing=decks.get(tab.buffer)
    if(existing || !open || !isProfileId(tab.profile)) return existing
    const deck=createDeck(tab.profile)
    decks.set(tab.buffer,deck)
    return deck
  }
  const preview=(tab:ChatTab,href:string)=>{
    const url=addressOf(href)
    if(!url || !/^https?:\/\//i.test(href)) return false
    const deck=forChat(tab,true)
    if(!deck)return false
    const active=deck.state.get().active
    if(!active.location.get().url) active.location.set({url,title:''})
    else deck.add(url)
    return true
  }
  return {forChat,preview}
}

// A fresh, unguessable tab id is all the native window needs. Transfer the
// current address and profile directly between the two renderer windows.
export const popoutChannel = (id:string) => new BroadcastChannel('hermes.browser.'+id)
