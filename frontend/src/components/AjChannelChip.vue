<script setup lang="ts">
import { computed } from 'vue'

export type AjCanonicalChannel = 'TMALL' | 'DOUYIN' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'

const props = withDefaults(
  defineProps<{
    channel: string
    label?: string
    size?: 'sm' | 'md'
  }>(),
  {
    label: '',
    size: 'md',
  },
)

interface ChannelMeta {
  code: AjCanonicalChannel | 'OTHER'
  label: string
  cssClass: string
}

const CHANNEL_MAP: Record<string, ChannelMeta> = {
  TMALL: { code: 'TMALL', label: '天猫', cssClass: 'is-tmall' },
  天猫: { code: 'TMALL', label: '天猫', cssClass: 'is-tmall' },
  ZHITONGCHE: { code: 'TMALL', label: '直通车', cssClass: 'is-tmall' },
  YINLI_MOFANG: { code: 'TMALL', label: '引力魔方', cssClass: 'is-tmall' },
  DOUYIN: { code: 'DOUYIN', label: '抖音', cssClass: 'is-douyin' },
  抖音: { code: 'DOUYIN', label: '抖音', cssClass: 'is-douyin' },
  QIANCHUAN_CARD: { code: 'DOUYIN', label: '千川商品卡', cssClass: 'is-douyin' },
  WECHAT_VIDEO: { code: 'WECHAT_VIDEO', label: '视频号', cssClass: 'is-wechat' },
  WECHAT_HEAT: { code: 'WECHAT_VIDEO', label: '视频号加热', cssClass: 'is-wechat' },
  视频号: { code: 'WECHAT_VIDEO', label: '视频号', cssClass: 'is-wechat' },
  微信视频号: { code: 'WECHAT_VIDEO', label: '视频号', cssClass: 'is-wechat' },
  XIAOHONGSHU: { code: 'XIAOHONGSHU', label: '小红书', cssClass: 'is-xhs' },
  小红书: { code: 'XIAOHONGSHU', label: '小红书', cssClass: 'is-xhs' },
  ALL_CHANNELS: { code: 'OTHER', label: '全渠道', cssClass: 'is-neutral' },
}

const resolved = computed<ChannelMeta>(() => {
  const raw = (props.channel || '').trim()
  const direct = CHANNEL_MAP[raw] ?? CHANNEL_MAP[raw.toUpperCase()]
  if (direct) {
    return {
      ...direct,
      label: props.label || direct.label,
    }
  }
  return {
    code: 'OTHER',
    label: props.label || raw || '全渠道',
    cssClass: 'is-neutral',
  }
})
</script>

<template>
  <span
    class="aj-channel-chip"
    :class="[resolved.cssClass, `is-${size}`]"
    :data-channel="resolved.code"
    data-testid="aj-channel-chip"
  >
    {{ resolved.label }}
  </span>
</template>

<style scoped>
.aj-channel-chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 22px;
  padding: 0 8px;
  border-radius: var(--aj-r-sm);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  color: #ffffff;
  white-space: nowrap;
  flex-shrink: 0;
}

.aj-channel-chip.is-sm {
  height: 20px;
  padding: 0 6px;
  font-size: 11px;
}

.aj-channel-chip.is-tmall {
  background-color: var(--aj-ch-tmall-chip, #c2410c);
}

.aj-channel-chip.is-douyin {
  background-color: var(--aj-ch-douyin-chip, #c02668);
}

.aj-channel-chip.is-wechat {
  background-color: var(--aj-ch-wechat-chip, #2d5bff);
}

.aj-channel-chip.is-xhs {
  background-color: var(--aj-ch-xhs-chip, #5b3fe0);
}

.aj-channel-chip.is-neutral {
  background-color: var(--aj-ink-2, #5f5a53);
}
</style>
