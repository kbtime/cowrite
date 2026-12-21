<script lang="ts">
import { defineComponent, h, type VNodeChild } from 'vue'
import iconsData from '../icons.json'

export interface IconNode {
  tag: string
  attrs: Record<string, string>
  children: Array<IconNode | string>
}

const icons = iconsData as unknown as Record<string, IconNode>

function renderNode(node: IconNode | string): VNodeChild {
  if (typeof node === 'string') return node
  return h(node.tag, node.attrs, (node.children || []).map(renderNode))
}

export const SourceIcon = defineComponent({
  name: 'AppIcon',
  props: {
    name: { type: String, required: true },
  },
  setup(props) {
    return () => {
      const icon = icons[props.name]
      return icon ? renderNode(icon) : null
    }
  },
})

export default SourceIcon
</script>
