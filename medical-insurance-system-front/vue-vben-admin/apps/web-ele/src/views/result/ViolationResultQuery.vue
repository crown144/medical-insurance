<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';

import { Filter, Refresh, Search, View } from '@element-plus/icons-vue';
import { ElMessage } from 'element-plus';

// 引入 API
import { getTaskResultListApi } from '../../api/result';
import {
  getRuleNameEnglish,
  getRuleTypeLabel,
  getViolationReasonEnglish,
} from '../../config/rule-type';

const router = useRouter();

// 搜索表单
const searchForm = reactive({
  keyword: '', // 住院号
  dept: '', // 科室（目前后端暂不支持，先保留UI）
  ruleType: '', // 规则类型（目前后端支持 drug_name，type 暂时不支持过滤，先保留UI）
  ruleName: '', // 规则/药品名称
  taskId: '', // 任务号
  dateRange: [] as string[], // 出院时间范围
});

const isLoading = ref(false);
const tableData = ref<any[]>([]);
const total = ref(0);
const currentPage = ref(1);
const pageSize = ref(10);

// 获取全量违规数据
const fetchTableData = async () => {
  isLoading.value = true;
  try {
    const params: any = {
      page: currentPage.value,
      page_size: pageSize.value,
      // 灵活构造查询参数
      task: searchForm.taskId || undefined,
      hospitalization_id__icontains: searchForm.keyword || undefined,
      rule__drug_name__icontains: searchForm.ruleName || undefined,
      // 日期过滤：假设后端支持 year/month，或者 start/end
      // discharge_date__year: searchForm.dateRange?.[0]?.split('-')[0],
    };

    const res = await getTaskResultListApi(params);
    const data = res.data;
    console.log('API Response Results (First Item):', data.results?.[0]); // 🟢 Debug Log

    total.value = data.count || 0;

    tableData.value = (data.results || []).map((item: any) => {
      // 1. 解析任务ID (增强兼容性)
      const rawTask =
        item.task ||
        item.task_id ||
        item.taskId ||
        item.audit_task ||
        item.audit_task_id;
      // 🟢 修复：无论 rawTask 是对象还是数字，都统一转为字符串 ID
      const taskId =
        typeof rawTask === 'object' && rawTask !== null
          ? String(rawTask.id)
          : String(rawTask || '');

      // 2. 违规项目：优先使用规则定义的 drug_name
      // 用户明确要求：违规项目为...将medical_insurance.rules_rule表中对应drug_name字段作为违规项目
      const ruleDrugName = item.rule?.drugName || item.rule?.drug_name;

      let finalRuleName = ruleDrugName;

      // 如果规则中没有 drug_name，则尝试从 violation_item 解析 (兼容旧逻辑)
      if (!finalRuleName) {
        let parsedItemName = '';
        try {
          if (item.violation_item) {
            const validJson = item.violation_item
              .replaceAll("'", '"')
              .replaceAll('None', 'null');
            if (validJson.trim().startsWith('{')) {
              const detailObj = JSON.parse(validJson);
              parsedItemName =
                detailObj.name ||
                detailObj.drug_name ||
                detailObj.item_name ||
                detailObj.xmname ||
                detailObj.xmmc ||
                detailObj['收费项目名称'] ||
                detailObj['收费项目代码'] ||
                '';
            } else {
              parsedItemName = item.violation_item;
            }
          }
        } catch {
           if (item.violation_item && !item.violation_item.trim().startsWith('{')) {
             parsedItemName = item.violation_item;
           }
        }
        finalRuleName = parsedItemName || 'Unknown Item';
      }

      return {
        id: item.id,
        // 🟢 修复：确保 taskId 不为 "undefined" 或 "null" 字符串
        taskId: taskId && taskId !== 'undefined' && taskId !== 'null' ? taskId : '#', // 关联任务ID
        hosNo: item.hospitalization_id,
        patientName: 'Unknown', // 数据源暂无
        dept: '-', // 数据源暂无
        doctor: '-', // 数据源暂无
        // 违规信息
        ruleName: getRuleNameEnglish(finalRuleName) || finalRuleName,
        ruleType: item.rule?.type || 'General Rule',
        ruleTypeLabel: getRuleTypeLabel(item.rule?.type) || 'General Rule',
        reason: getViolationReasonEnglish(item.reason) || item.reason,
        // 时间信息
        visitDate: '-', // 就诊时间暂无
        dischargeTime: item.discharge_date
          ? new Date(item.discharge_date).toLocaleDateString('en-US')
          : '-', // 出院时间
        createTime: item.created_at
          ? new Date(item.created_at).toLocaleString('en-US', { hour12: false })
          : '-',
      };
    });
  } catch (error) {
    console.error(error);
    ElMessage.error('Query failed.');
  } finally {
    isLoading.value = false;
  }
};

const handleSearch = () => {
  currentPage.value = 1;
  fetchTableData();
};

const handleReset = () => {
  searchForm.keyword = '';
  searchForm.dept = '';
  searchForm.ruleType = '';
  searchForm.ruleName = '';
  searchForm.taskId = '';
  searchForm.dateRange = [];
  handleSearch();
};

const handlePageChange = (val: number) => {
  currentPage.value = val;
  fetchTableData();
};

// 跳转详情（复用 AuditDetail）
const goToDetail = (row: any) => {
  router.push({
    name: 'ResultAuditViewDetail',
    query: {
      taskId: String(row.taskId), // 这里需要任务ID
      hospitalizationId: row.hosNo,
      resultId: row.id,
    },
  });
};

// 跳转任务列表
const goToTask = (taskId: string) => {
  if (!taskId || taskId === '#') return;
  router.push({
    name: 'ResultTaskItems', // 修正路由名称
    query: { taskId },
  });
};

onMounted(() => {
  fetchTableData();
});
</script>

<template>
  <div class="page-wrap">
    <div class="content-card">
      <div class="page-title">
        <span class="page-title__icon" aria-hidden="true">
          <el-icon :size="24"><Search /></el-icon>
        </span>
        <div class="page-title__copy">
          <div class="title-main">Violation Query</div>
          <div class="title-sub">Full Violation Search &amp; Analysis</div>
        </div>
      </div>

      <div class="query-card">
        <el-form :model="searchForm" label-position="top" class="search-form">
          <el-row :gutter="20">
            <el-col :span="6">
              <el-form-item label="Hospitalization ID">
                <el-input
                  v-model="searchForm.keyword"
                  placeholder="Enter hospitalization ID"
                  clearable
                  prefix-icon="Search"
                  @keyup.enter="handleSearch"
                />
              </el-form-item>
            </el-col>
            <el-col :span="6">
              <el-form-item label="Task ID">
                <el-input
                  v-model="searchForm.taskId"
                  placeholder="For example: 10096"
                  clearable
                  @keyup.enter="handleSearch"
                />
              </el-form-item>
            </el-col>
            <el-col :span="6">
              <el-form-item label="Rule / Drug Name">
                <el-input
                  v-model="searchForm.ruleName"
                  placeholder="For example: Glucose Test"
                  clearable
                  @keyup.enter="handleSearch"
                />
              </el-form-item>
            </el-col>
            <el-col :span="6" class="btn-col">
              <div class="search-btns">
                <el-button
                  type="primary"
                  :icon="Search"
                  @click="handleSearch"
                  :loading="isLoading"
                >
                  Search
                </el-button>
                <el-button :icon="Refresh" @click="handleReset">Reset</el-button>
              </div>
            </el-col>
          </el-row>
        </el-form>
      </div>

      <div class="table-container">
        <div class="table-header">
          <div class="left-tip">
            <el-icon><Filter /></el-icon>
            Found
            <span class="highlight-num">{{ total }}</span>
            suspected violation records
          </div>
        </div>

        <el-table
          :data="tableData"
          v-loading="isLoading"
          style="width: 100%"
          class="custom-table"
        >
          <el-table-column prop="hosNo" label="Hospitalization ID" width="160" fixed />

          <el-table-column label="Source Task" width="120" align="center">
            <template #default="{ row }">
              <el-link
                v-if="row.taskId && row.taskId !== '#'"
                type="primary"
                :underline="false"
                class="task-link"
                @click="goToTask(row.taskId)"
              >
                #{{ row.taskId }}
              </el-link>
              <span v-else class="text-gray-400">-</span>
            </template>
          </el-table-column>

          <el-table-column
            label="Violation Item"
            min-width="200"
            show-overflow-tooltip
          >
            <template #default="{ row }">
              <span class="font-bold text-gray-700">{{ row.ruleName }}</span>
            </template>
          </el-table-column>

          <el-table-column label="Violation Type" width="160">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">
                {{ row.ruleTypeLabel }}
              </el-tag>
            </template>
          </el-table-column>

          <el-table-column
            prop="reason"
            label="Reason"
            min-width="250"
            show-overflow-tooltip
          />

          <el-table-column
            prop="dischargeTime"
            label="Discharge Date"
            width="140"
            align="center"
          />

          <el-table-column
            prop="createTime"
            label="Detected At"
            width="180"
            align="center"
            class-name="text-gray-500 text-xs"
          />

          <el-table-column
            label="Actions"
            width="100"
            fixed="right"
            align="center"
          >
            <template #default="{ row }">
              <el-button
                type="primary"
                link
                :icon="View"
                @click="goToDetail(row)"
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
            background
            layout="total, sizes, prev, pager, next, jumper"
            :total="total"
            :page-sizes="[10, 20, 50]"
            @size-change="handlePageChange"
            @current-change="handlePageChange"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 复用您的 CSS，稍作微调以适配新列 */
.page-wrap {
  background: #f5f7fb;
  padding: 18px;
  min-height: calc(100vh - 36px);
  max-width: 1400px;
  margin-inline: auto;
}
/* Grouping shell only - the sections below carry the surfaces. */
.content-card {
  padding: 0;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}
/* Filters are a recessed tool area. */
.query-card {
  margin-bottom: 18px;
  padding: 16px 18px 0;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}
.btn-col {
  display: flex;
  align-items: flex-end;
} /* 按钮对齐 */
.search-btns {
  display: flex;
  gap: 10px;
  margin-bottom: 18px;
} /* 按钮间距 */
.table-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.highlight-num {
  color: #409eff;
  font-weight: 700;
  font-size: 15px;
  margin: 0 2px;
}
/* The table is the PANEL surface. */
.custom-table {
  overflow: hidden;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}
.custom-table :deep(.el-table__cell) {
  border-right: none;
}
.custom-table :deep(th.el-table__cell) {
  height: 40px;
  color: #64748b;
  background: #f8fafc;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .01em;
}
.custom-table :deep(td.el-table__cell) {
  padding: 11px 0;
  color: #334155;
  font-size: 13px;
  line-height: 20px;
}
.custom-table :deep(.el-table__row:hover > td.el-table__cell) {
  background: #f8fafc;
}
.task-link {
  font-family: monospace;
  font-size: 13px;
}
.pagination-bar {
  display: flex;
  justify-content: flex-end;
  padding: 14px 4px 0;
}
.font-bold {
  font-weight: 700;
}
.text-gray-700 {
  color: #374151;
}
:deep(.el-form-item__label) {
  padding-bottom: 4px;
  font-weight: 500;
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
