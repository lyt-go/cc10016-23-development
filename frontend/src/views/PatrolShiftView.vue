<template>
  <section class="page" data-module="patrol_shift">
    <header class="page-head">
      <div>
        <h2>巡护替班领用</h2>
        <p class="page-desc">
          装备报修后为巡护排定替班：验收合格前原装备不能出勤，备用装备送达签收后才可记入任务，
          同一巡护只兑现一台实际出勤设备。
        </p>
      </div>
      <div class="page-actions">
        <label class="inline-field">
          <span>当前操作班组</span>
          <input v-model="currentTeam" data-testid="current-team" placeholder="如：甲班" />
        </label>
        <button class="btn" data-testid="refresh-shifts" type="button" @click="reload">刷新</button>
      </div>
    </header>

    <form class="analysis-form" data-testid="repair-form" @submit.prevent="submitRepair">
      <label>
        <span>巡护记录</span>
        <select v-model="repair.patrol_id" data-testid="repair-patrol" required>
          <option value="">请选择巡护</option>
          <option v-for="patrol in patrols" :key="patrol.id" :value="String(patrol.id)">
            #{{ patrol.id }} {{ patrol.巡护路线 }}（{{ patrol.责任班组 || patrol.巡护人员 }}）
          </option>
        </select>
      </label>
      <label>
        <span>报修原装备</span>
        <select v-model="repair.equipment_id" data-testid="repair-equipment" required>
          <option value="">请选择装备</option>
          <option v-for="equipment in equipments" :key="equipment.id" :value="String(equipment.id)">
            {{ equipment.装备编号 || equipment.id }} {{ equipment.装备名称 }}（{{ equipment.status }}）
          </option>
        </select>
      </label>
      <label>
        <span>责任班组</span>
        <input v-model="repair.team" data-testid="repair-team" placeholder="留空则取巡护责任班组" />
      </label>
      <button class="btn primary" data-testid="submit-repair" type="submit">报修并排定替班</button>
    </form>

    <p v-if="errorMessage" class="error-text" data-testid="shift-error">{{ errorMessage }}</p>
    <p v-if="notice" class="notice-text" data-testid="shift-notice">{{ notice }}</p>

    <table class="data-table">
      <thead>
        <tr>
          <th>工作</th>
          <th>巡护</th>
          <th>责任班组</th>
          <th>原装备</th>
          <th>备用装备</th>
          <th>状态</th>
          <th>建议</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="shift in shifts" :key="shift.id">
          <tr :data-testid="`shift-row-${shift.id}`" :data-status="shift.status">
            <td>#{{ shift.id }}</td>
            <td>{{ shift.route }}</td>
            <td>{{ shift.team }}</td>
            <td>{{ shift.original_equipment_code }}</td>
            <td>
              {{ shift.backup_equipment_code || '—' }}
              <small v-if="shift.backup_status">（{{ shift.backup_status }}）</small>
            </td>
            <td>{{ shift.status }}</td>
            <td class="decision-cell">{{ decisionFor(shift).message }}</td>
            <td class="row-actions">
              <button class="link" type="button" @click="toggle(shift.id)">
                {{ expandedId === shift.id ? '收起' : '处理' }}
              </button>
            </td>
          </tr>
          <tr v-if="expandedId === shift.id">
            <td :colspan="8">
              <div class="shift-panel">
                <div class="shift-panel-grid">
                  <label v-if="decisionFor(shift).can_use_backup || shift.backup_status === '待送达'">
                    <span>领队选择实际出勤设备</span>
                    <select v-model="forms[shift.id].choice">
                      <option value="original">原装备 {{ shift.original_equipment_code }}</option>
                      <option value="backup">备用装备 {{ shift.backup_equipment_code }}</option>
                    </select>
                  </label>
                  <label>
                    <span>备用装备（签出用）</span>
                    <select v-model="forms[shift.id].backup_equipment_id">
                      <option value="">请选择备用装备</option>
                      <option v-for="equipment in availableEquipments" :key="equipment.id" :value="String(equipment.id)">
                        {{ equipment.装备编号 || equipment.id }} {{ equipment.装备名称 }}
                      </option>
                    </select>
                  </label>
                  <label>
                    <span>验收回执号</span>
                    <input v-model="forms[shift.id].receipt_no" placeholder="验收合格回执号" />
                  </label>
                  <label>
                    <span>交接回执号</span>
                    <input v-model="forms[shift.id].handover_receipt" placeholder="交接回执号" />
                  </label>
                </div>
                <div class="row-actions">
                  <button class="btn" data-testid="action-checkout" type="button" @click="act(shift, 'checkout')">
                    库管签出备用
                  </button>
                  <button class="btn" data-testid="action-sign" type="button" @click="act(shift, 'sign')">
                    班组签收替换装备
                  </button>
                  <button class="btn" data-testid="action-release" type="button" @click="act(shift, 'release')">
                    收回未用名额
                  </button>
                  <button class="btn" data-testid="action-acceptance" type="button" @click="act(shift, 'acceptance')">
                    验收回执
                  </button>
                  <button class="btn primary" data-testid="action-handover" type="button" @click="act(shift, 'handover')">
                    确认交接
                  </button>
                  <button class="btn primary" data-testid="action-attendance" type="button" @click="act(shift, 'attendance')">
                    提交出勤/日志
                  </button>
                </div>
                <p v-if="shift.actual_equipment_code" class="page-foot">
                  实际出勤：{{ shift.actual_equipment_code }}（{{ shift.equipment_source }}），
                  领用凭据：{{ shift.credential_id }}
                </p>
              </div>
            </td>
          </tr>
        </template>
        <tr v-if="!shifts.length">
          <td :colspan="8" class="empty-state">暂无替班工作，请在上方为报修装备排定巡护替班。</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  applyPatrolShiftAction,
  listEntries,
  listPatrolShifts,
  reportPatrolRepair,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

type Shift = Record<string, any>
type ShiftForm = {
  choice: string
  backup_equipment_id: string
  receipt_no: string
  handover_receipt: string
}

const shifts = ref<Shift[]>([])
const patrols = ref<EntryRow[]>([])
const equipments = ref<EntryRow[]>([])
const currentTeam = ref('甲班')
const errorMessage = ref('')
const notice = ref('')
const expandedId = ref<number | null>(null)
const forms = reactive<Record<number, ShiftForm>>({})
const repair = reactive({ patrol_id: '', equipment_id: '', team: '' })

const availableEquipments = computed(() =>
  equipments.value.filter((item) => item.status !== '待维修' && item.status !== '使用中'),
)

function formFor(shiftId: number): ShiftForm {
  if (!forms[shiftId]) {
    forms[shiftId] = {
      choice: 'original',
      backup_equipment_id: '',
      receipt_no: '',
      handover_receipt: '',
    }
  }
  return forms[shiftId]
}

function decisionFor(shift: Shift): Record<string, any> {
  const originalReady = Boolean(shift.original_available)
  const backupDelivered = Boolean(shift.backup_delivered) && shift.backup_status === '已签收'
  let message = ''
  if (shift.status === '已完成') {
    message = `已完成出勤：实际使用 ${shift.actual_equipment_code}，凭据 ${shift.credential_id}`
  } else if (originalReady && backupDelivered) {
    message = '原装备已验收、备机也已送达，两套安排均可行，请领队二选一。'
  } else if (originalReady && shift.backup_status === '待送达') {
    message = '原装备已验收合格，可按原装备上路；未送达的备机名额可收回。'
  } else if (originalReady) {
    message = '原装备已验收合格，可按原装备上路。'
  } else if (backupDelivered) {
    message = '原装备仍待维修，备机已送达签收，应收备机出勤。'
  } else if (shift.backup_status === '待送达') {
    message = '备机已签出但尚未送达，不能记入任务。'
  } else {
    message = '原装备待维修，尚未安排可用装备，不能出勤。'
  }
  return {
    message,
    can_use_original: originalReady,
    can_use_backup: backupDelivered,
  }
}

function toggle(shiftId: number) {
  expandedId.value = expandedId.value === shiftId ? null : shiftId
  formFor(shiftId)
}

async function submitRepair() {
  errorMessage.value = ''
  notice.value = ''
  if (!repair.patrol_id || !repair.equipment_id) {
    errorMessage.value = '请选择巡护和要报修的原装备'
    return
  }
  try {
    const result = await reportPatrolRepair({
      patrol_id: repair.patrol_id,
      equipment_id: repair.equipment_id,
      team: repair.team || currentTeam.value,
    })
    notice.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '报修失败'
  }
}

async function act(shift: Shift, action: string) {
  errorMessage.value = ''
  notice.value = ''
  const form = formFor(shift.id)
  const payload: Record<string, string> = { team: currentTeam.value }
  if (action === 'checkout') {
    if (!form.backup_equipment_id) {
      errorMessage.value = '请先选择要签出的备用装备'
      return
    }
    payload.backup_equipment_id = form.backup_equipment_id
  }
  if (action === 'acceptance') {
    if (!form.receipt_no) {
      errorMessage.value = '请填写验收合格回执号'
      return
    }
    payload.receipt_no = form.receipt_no
    payload.result = '合格'
  }
  if (action === 'handover') {
    payload.choice = form.choice
    if (form.handover_receipt) payload.handover_receipt = form.handover_receipt
  }
  try {
    const result = await applyPatrolShiftAction(shift.id, action, payload)
    notice.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  try {
    const [shiftList, patrolPage, equipmentPage] = await Promise.all([
      listPatrolShifts(),
      listEntries('patrol_record', {}),
      listEntries('equipment_mgmt', {}),
    ])
    shifts.value = shiftList
    patrols.value = patrolPage.items
    equipments.value = equipmentPage.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '替班数据读取失败'
  }
}

onMounted(reload)
</script>
