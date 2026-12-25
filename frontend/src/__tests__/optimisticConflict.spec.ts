import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { AxiosError, AxiosHeaders, type InternalAxiosRequestConfig } from 'axios'
import { ElMessage } from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import http, { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import OptimisticConflictModal from '@/components/OptimisticConflictModal.vue'
import { useConflictStore } from '@/stores/conflictStore'

describe('409 / 40901 乐观锁并发冲突拦截器与 OptimisticConflictModal 左右 Diff 合并提交', () => {
  const originalAdapter = http.defaults.adapter

  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    http.defaults.adapter = originalAdapter
  })

  it('捕获 40901 后打开左右 Diff 对比弹窗，点击【基于最新版本继续提交】携带新 version 与新幂等键重提成功', async () => {
    const recordedConfigs: InternalAxiosRequestConfig[] = []
    const onResolved = vi.fn()
    let callCount = 0

    http.defaults.adapter = async (config) => {
      recordedConfigs.push(config)
      callCount += 1
      if (callCount === 1) {
        throw new AxiosError(
          'Conflict',
          'ERR_BAD_REQUEST',
          config,
          {},
          {
            status: 409,
            statusText: 'Conflict',
            headers: {},
            config,
            data: {
              code: BIZ_ERROR_CODES.OPTIMISTIC_LOCK_CONFLICT,
              message: '工单已被同事更新，请核对最新版本后再提交',
              trace_id: 'tr-40901-a',
              data: {
                entity_label: '异常督办工单 TKT-20261224-0019',
                expected_version: 3,
                new_version: 4,
                latest_record: {
                  version: 4,
                  ticket_status: 'SUPERVISED',
                  rectify_summary: '视觉主管已追加复核要求：需补充洗唛近拍图',
                  supervise_comment: '请于今日 22:00 前完成双签闭环',
                },
              },
            },
          },
        )
      }
      // 第二次基于 new_version=4 重试返回 200 OK
      return {
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
        data: {
          code: 0,
          message: 'ok',
          trace_id: 'tr-40901-retry-ok',
          data: { version: 5, ticket_status: 'PENDING_REVIEW' },
        },
      }
    }

    const modalWrapper = mount(OptimisticConflictModal, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus],
      },
    })

    const localDraft = {
      version: 3,
      ticket_status: 'RECTIFYING',
      rectify_summary: '已修正天猫详情页第3屏成分文案为绵羊毛85%桑蚕丝15%',
      supervise_comment: '请于今日 22:00 前完成双签闭环',
    }

    await expect(
      http.put('/v1/alerts/TKT-20261224-0019/rectify', localDraft, {
        meta: {
          draftPayload: localDraft,
          onConflictResolved: onResolved,
        },
      }),
    ).rejects.toBeInstanceOf(ApiBizError)

    await nextTick()

    const conflictStore = useConflictStore()
    expect(conflictStore.visible).toBe(true)
    expect(conflictStore.expectedVersion).toBe(3)
    expect(conflictStore.newVersion).toBe(4)
    expect(conflictStore.changedCount).toBe(2)

    // 校验弹窗内容展示左右版本对比
    const bodyText = document.body.textContent ?? ''
    expect(bodyText).toContain('并发版本冲突 (40901)')
    expect(bodyText).toContain('同事刚保存的最新服务端状态 (v4)')
    expect(bodyText).toContain('您当前填写的草稿 (v3)')
    expect(bodyText).toContain('视觉主管已追加复核要求')
    expect(bodyText).toContain('已修正天猫详情页第3屏成分文案')

    // 验证存在差异行被正确标记
    const rectifyRow = document.body.querySelector('tr[data-field="rectify_summary"]')
    expect(rectifyRow?.getAttribute('data-changed')).toBe('true')
    const sameRow = document.body.querySelector('tr[data-field="supervise_comment"]')
    expect(sameRow?.getAttribute('data-changed')).toBe('false')

    // 点击【基于最新版本继续提交】
    const retryBtn = document.body.querySelector('[data-testid="conflict-retry-btn"]') as HTMLButtonElement
    expect(retryBtn).toBeTruthy()
    retryBtn.click()

    await vi.waitFor(() => {
      expect(conflictStore.visible).toBe(false)
    })

    expect(recordedConfigs).toHaveLength(2)
    expect(onResolved).toHaveBeenCalledTimes(1)

    // 校验第二次重试携带了更新后的 version=4 和全新的 Idempotency-Key
    const retryBody =
      typeof recordedConfigs[1]!.data === 'string'
        ? JSON.parse(recordedConfigs[1]!.data)
        : recordedConfigs[1]!.data
    expect(retryBody.version).toBe(4)
    expect(retryBody.rectify_summary).toBe(localDraft.rectify_summary)

    const firstKey = AxiosHeaders.from(recordedConfigs[0]!.headers).get('Idempotency-Key')
    const retryKey = AxiosHeaders.from(recordedConfigs[1]!.headers).get('Idempotency-Key')
    expect(firstKey).toBeTruthy()
    expect(retryKey).toBeTruthy()
    expect(retryKey).not.toBe(firstKey)

    modalWrapper.unmount()
  })

  it('当 40901 响应未携带 latest_record 时自动调用 meta.fetchLatest 拉取服务端最新状态，并支持【放弃草稿采用最新】', async () => {
    const fetchLatestSpy = vi.fn().mockResolvedValue({
      version: 9,
      record: {
        version: 9,
        live_price: 899,
        remark: '运营主管刚刚核准调整后的直播价',
      },
    })
    const onAdopted = vi.fn()

    http.defaults.adapter = async (config) => {
      throw new AxiosError(
        'Conflict',
        'ERR_BAD_REQUEST',
        config,
        {},
        {
          status: 409,
          statusText: 'Conflict',
          headers: {},
          config,
          data: {
            code: BIZ_ERROR_CODES.OPTIMISTIC_LOCK_CONFLICT,
            message: '并发版本冲突，请刷新重试',
            trace_id: 'tr-40901-b',
            data: {
              expected_version: 8,
              current_version: 9,
            },
          },
        },
      )
    }

    await expect(
      http.patch(
        '/v1/products/88/price',
        { version: 8, live_price: 929, remark: '草稿直播价' },
        {
          meta: {
            conflictEntityLabel: '商品价格台账 SPU-88',
            fetchLatest: fetchLatestSpy,
            onConflictAdopted: onAdopted,
          },
        },
      ),
    ).rejects.toBeInstanceOf(ApiBizError)

    expect(fetchLatestSpy).toHaveBeenCalledTimes(1)

    const conflictStore = useConflictStore()
    expect(conflictStore.visible).toBe(true)
    expect(conflictStore.entityLabel).toBe('商品价格台账 SPU-88')
    expect(conflictStore.newVersion).toBe(9)
    expect(conflictStore.serverSnapshot?.live_price).toBe(899)

    conflictStore.adoptServerLatest()
    expect(conflictStore.visible).toBe(false)
    expect(onAdopted).toHaveBeenCalledWith(
      {
        version: 9,
        live_price: 899,
        remark: '运营主管刚刚核准调整后的直播价',
      },
      9,
    )
  })

  it('非乐观锁冲突（如 40902 重复货号）不误弹 OptimisticConflictModal', async () => {
    http.defaults.adapter = async (config) => {
      throw new AxiosError(
        'Conflict',
        'ERR_BAD_REQUEST',
        config,
        {},
        {
          status: 409,
          statusText: 'Conflict',
          headers: {},
          config,
          data: {
            code: BIZ_ERROR_CODES.DUPLICATE_SPU_OR_SKU,
            message: '款号 SPU-001 已存在',
            trace_id: 'tr-40902',
            data: null,
          },
        },
      )
    }

    await expect(http.post('/v1/products', { spu_code: 'SPU-001' })).rejects.toMatchObject({
      code: BIZ_ERROR_CODES.DUPLICATE_SPU_OR_SKU,
    })

    const conflictStore = useConflictStore()
    expect(conflictStore.visible).toBe(false)
  })

  it('对齐 DEV-004 后端契约：解析 entity_type/entity_id 并对幂等冲突 reason 不误弹 Diff 弹窗', async () => {
    const warnSpy = vi
      .spyOn(ElMessage, 'warning')
      .mockImplementation(() => ({ close: () => {} }) as never)

    // 1. 幂等载荷冲突 (reason=idempotency_payload_mismatch) -> 温和提示，不弹窗
    http.defaults.adapter = async (config) => {
      throw new AxiosError(
        'Conflict',
        'ERR_BAD_REQUEST',
        config,
        {},
        {
          status: 409,
          statusText: 'Conflict',
          headers: {},
          config,
          data: {
            code: BIZ_ERROR_CODES.OPTIMISTIC_LOCK_CONFLICT,
            message: '幂等键重复但请求载荷不一致',
            trace_id: 'tr-idem-40901',
            data: { reason: 'idempotency_payload_mismatch' },
          },
        },
      )
    }

    await expect(http.post('/v1/procurement/orders', { qty: 200 })).rejects.toBeInstanceOf(
      ApiBizError,
    )
    const conflictStore = useConflictStore()
    expect(conflictStore.visible).toBe(false)
    expect(warnSpy).toHaveBeenCalledWith('幂等键重复但请求载荷不一致')

    // 2. 后端标准 entity_type + entity_id 40901 -> 自动拼接实体标题
    http.defaults.adapter = async (config) => {
      throw new AxiosError(
        'Conflict',
        'ERR_BAD_REQUEST',
        config,
        {},
        {
          status: 409,
          statusText: 'Conflict',
          headers: {},
          config,
          data: {
            code: BIZ_ERROR_CODES.OPTIMISTIC_LOCK_CONFLICT,
            message: '工单版本冲突',
            trace_id: 'tr-entity-40901',
            data: {
              entity_type: 'gov_alert_ticket',
              entity_id: 'TKT-20261224-0019',
              expected_version: 2,
              current_version: 3,
              new_version: 3,
              latest_record: { version: 3, ticket_status: 'CLOSED' },
            },
          },
        },
      )
    }

    await expect(
      http.put('/v1/alerts/TKT-20261224-0019', { version: 2, ticket_status: 'RECTIFYING' }),
    ).rejects.toBeInstanceOf(ApiBizError)
    expect(conflictStore.visible).toBe(true)
    expect(conflictStore.entityLabel).toBe('gov_alert_ticket #TKT-20261224-0019')
    expect(conflictStore.newVersion).toBe(3)
  })
})
