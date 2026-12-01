<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { Document, Refresh, Search, View } from '@element-plus/icons-vue';
import { ElMessage, ElMessageBox } from 'element-plus';

import { baseRequestClient } from '../../api/request';
import { getTaskResultListApi } from '../../api/result';
import { executeTaskApi } from '../../api/task';
import {
  getRuleNameEnglish,
  getRuleTypeLabel,
  getViolationReasonEnglish,
} from '../../config/rule-type';

const route = useRoute();
const router = useRouter();

const taskId = ref(String(route.query.taskId || ''));
const taskName = ref(String(route.query.taskName || ''));

const isLoading = ref(false);
const isRecalculating = ref(false);
const tableData = ref<any[]>([]);
const total = ref(0);
const currentPage = ref(1);
const pageSize = ref(10);

const filterForm = reactive({
  hosId: '',
  drugKey: '',
  dept: '',
  date: '',
});

const fetchTaskInfo = async () => {
  if (!taskId.value) return;
  try {
    const res = await baseRequestClient.get<any>(`/tasks/${taskId.value}/`);
    taskName.value = res.data.name;
  } catch (error) {
    console.error(error);
  }
};

// --- 核心修改在这里 ---
const fetchTableData = async () => {
  if (!taskId.value) return;
  isLoading.value = true;
  try {
    const params: any = {
      // 🔴 关键修改：后端要 'task_id'，前端就传 'task_id'
      task_id: taskId.value,

      page: currentPage.value,
      page_size: pageSize.value,
      hospitalization_id__icontains: filterForm.hosId || undefined,
    };

    const res = await getTaskResultListApi(params);
    const data = res.data;

    total.value = data.count || 0;

    tableData.value = (data.results || []).map((item: any) => {
      // 解析 JSON 字符串
      let detailObj: any = {};
      let parsedItemName = '';
      try {
        if (item.violation_item) {
          const validJson = item.violation_item
            .replaceAll("'", '"')
            .replaceAll('None', 'null');
          detailObj = JSON.parse(validJson);
          // 尝试从常见的字段中提取名称
          parsedItemName =
            detailObj.name ||
            detailObj.drug_name ||
            detailObj.item_name ||
            detailObj.xmname ||
            detailObj.xmmc ||
            detailObj['药品通用名'] ||
            detailObj['药物名称'] ||
            detailObj['药品名称'] ||
            detailObj['收费项目名称'] ||
            detailObj['收费项目代码'] ||
            '';
        }
      } catch {}

      // 确定最终显示的名称
      let finalItemName = parsedItemName;
      if (!finalItemName) {
        // 如果不是 JSON，直接显示文本
        if (
          item.violation_item &&
          !item.violation_item.trim().startsWith('{')
        ) {
          finalItemName = item.violation_item;
        } else {
          // 兜底：使用规则中的名称
          finalItemName =
            item.rule?.drugName || item.rule?.drug_name || 'Unknown Item';
        }
      }

      return {
        id: item.id,
        hosNo: item.hospitalization_id,
        // 违规项目
        itemName: getRuleNameEnglish(finalItemName) || finalItemName,
        // 违规类型
        violationTypeRaw: item.rule?.type || item.rule?.description || 'General Rule',
        violationType: getRuleTypeLabel(item.rule?.type || item.rule?.description) || 'General Rule',
        // 违规原因
        reason: getViolationReasonEnglish(item.reason) || item.reason,
        // 时间
        time: item.created_at
          ? new Date(item.created_at).toLocaleString('en-US', { hour12: false })
          : '-',
        raw: item,
      };
    });
  } catch (error) {
    console.error('加载失败', error);
    ElMessage.error('Failed to load violation data.');
  } finally {
    isLoading.value = false;
  }
};

const handleSearch = () => {
  currentPage.value = 1;
  fetchTableData();
};

const handleReset = () => {
  filterForm.hosId = '';
  filterForm.drugKey = '';
  filterForm.dept = '';
  filterForm.date = '';
  handleSearch();
};

const handlePageChange = (val: number) => {
  currentPage.value = val;
  fetchTableData();
};

const goToAuditDetail = (row: any) => {
  router.push({
    name: 'ResultAuditViewDetail',
    query: {
      taskId: taskId.value,
      hospitalizationId: row.hosNo,
      resultId: row.id,
    },
  });
};

const requestModelRecalculation = async () => {
  if (!taskId.value || isRecalculating.value) return;
  try {
    await ElMessageBox.confirm(
      'The system will reload patient records and run the rules using the current task configuration. Existing violation details will be replaced by the new results.',
      'Confirm recalculation',
      {
        confirmButtonText: 'Recalculate',
        cancelButtonText: 'Cancel',
        type: 'warning',
      },
    );
    isRecalculating.value = true;
    await executeTaskApi(Number(taskId.value));
    ElMessage.success('Recalculation started. Redirecting to task execution.');
    await router.push({
      name: 'ExecuteRun',
      query: { taskId: taskId.value },
    });
  } catch (error) {
    if (error !== 'cancel') console.error('Failed to recalculate task', error);
  } finally {
    isRecalculating.value = false;
  }
};

onMounted(() => {
  if (taskId.value) {
    fetchTaskInfo();
    fetchTableData();
  }
});
</script>

<template>
  <div class="page-wrap">
    <div class="content-card">
      <div class="page-title">
        <span class="page-title__icon" aria-hidden="true">
          <el-icon :size="24"><Document /></el-icon>
        </span>
        <div class="page-title__copy">
          <div class="title-main">Task Result Details</div>
          <div class="title-sub">
            Task #{{ taskId }} · {{ taskName }}
            <span class="ml-2 text-gray-400"
              >({{ total }} violation clues found)</span
            >
          </div>
        </div>
      </div>

      <div class="query-card">
        <el-form :inline="true" :model="filterForm" class="filter-form">
          <el-row :gutter="16" style="width: 100%">
            <el-col :span="6">
              <el-form-item label="Hospitalization ID" style="width: 100%; margin-right: 0">
                <el-input
                  v-model="filterForm.hosId"
                  placeholder="Enter hospitalization ID"
                  style="width: 100%"
                  clearable
                  @keyup.enter="handleSearch"
                />
              </el-form-item>
            </el-col>
            <el-col :span="12" class="query-actions">
              <el-button
                type="primary"
                :icon="Search"
                @click="handleSearch"
                :loading="isLoading"
              >
                Search
              </el-button>
              <el-button :icon="Refresh" @click="handleReset">Reset</el-button>
              <el-button
                type="warning"
                :icon="Refresh"
                :loading="isRecalculating"
                :disabled="!taskId"
                @click="requestModelRecalculation"
              >
                Recalculate
              </el-button>
            </el-col>
          </el-row>
        </el-form>
      </div>

      <div class="table-card">
        <el-table
          :data="tableData"
          v-loading="isLoading"
          style="width: 100%"
        >
          <el-table-column type="index" width="50" align="center" label="#" />
          <el-table-column prop="hosNo" label="Hospitalization ID" width="180" />
          <el-table-column
            prop="itemName"
            label="Violation Item / Drug"
            width="220"
            show-overflow-tooltip
          >
            <template #default="{ row }">
              <span class="font-bold text-gray-700">{{ row.itemName }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="violationType" label="Violation Type" width="160">
            <template #default="{ row }">
              <el-tag
                size="small"
                :type="
                  row.violationTypeRaw?.includes('重复') ? 'warning' : 'danger'
                "
                effect="plain"
              >
                {{ row.violationType }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column
            prop="reason"
            label="Reason"
            min-width="300"
            show-overflow-tooltip
          />
          <el-table-column
            label="Actions"
            width="100"
            align="center"
            fixed="right"
          >
            <template #default="{ row }">
              <el-button
                type="primary"
                link
                :icon="View"
                @click="goToAuditDetail(row)"
              >
                Details
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="pagination-bar">
          <el-pagination
            v-model:current-page="currentPage"
            v-model:page-size="pageSize"
            :total="total"
            :page-sizes="[10, 20, 50]"
            background
            layout="total, sizes, prev, pager, next, jumper"
            @size-change="handlePageChange"
            @current-change="handlePageChange"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page-wrap {
  background: #f5f7fb;
  padding: 18px;
  min-height: calc(100vh - 36px);
  max-width: 1400px;
  margin-inline: auto;
}
/* The card is a grouping shell, not a surface. The PANEL surface is
   applied per section below, so the page does not read as one giant
   white block. */
.content-card {
  padding: 0;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}
/* Filters are a recessed tool area. */
.query-card {
  padding: 16px 18px 0;
  margin-bottom: 18px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}
.query-actions {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
}
/* The table is the PANEL surface. */
.table-card {
  overflow: hidden;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}
.table-card :deep(.el-table__cell) { border-right: none; }
.table-card :deep(th.el-table__cell) { height: 40px; color: #64748b; background: #f8fafc; font-size: 11px; font-weight: 600; }
.table-card :deep(td.el-table__cell) { padding: 11px 0; color: #334155; font-size: 13px; line-height: 20px; }
.table-card :deep(.el-table__row:hover > td.el-table__cell) { background: #f8fafc; }
.pagination-bar {
  display: flex;
  justify-content: flex-end;
  padding: 14px 4px 0;
}
.text-gray-700 {
  color: #374151;
}
.text-gray-400 {
  color: #9ca3af;
}
.font-bold {
  font-weight: 700;
}
:deep(.el-form-item) {
  margin-bottom: 0;
}
.page-title {
  display: flex;
  align-items: center;
  gap: 16px;
  min-height: 92px;
  padding: 4px 0 18px;
  margin-bottom: 20px;
  border-bottom: 1px solid #e2e8f0;
}
.page-title__icon {
  display: grid;
  flex: none;
  width: 40px;
  height: 40px;
  place-items: center;
  color: #0e7490;
  background: #ecfeff;
  border: 1px solid #c8eaf0;
  border-radius: 8px;
}
.page-title__copy { min-width: 0; }
.title-main {
  margin: 0;
  color: #0f172a;
  font-size: 28px;
  font-weight: 650;
  line-height: 1.18;
  letter-spacing: -0.015em;
}
.title-sub {
  margin: 5px 0 0;
  color: #475569;
  font-size: 13px;
  line-height: 20px;
}
@media (max-width: 1024px) {
  .page-wrap { padding: 14px; }
  .content-card { padding: 16px; }
  .page-title { align-items: flex-start; flex-wrap: wrap; }
  .query-card { padding: 14px 14px 0; }
}
@media (max-width: 768px) {
  .page-wrap { padding: 12px; }
  .content-card { padding: 14px 12px; }
  .page-title { align-items: flex-start; flex-wrap: wrap; }
  .title-main { font-size: 24px; }
  .page-title__icon { width: 40px; height: 40px; border-radius: 12px; }
  .query-actions { flex-wrap: wrap; }
  .pagination-bar { justify-content: center; }
}
</style>
