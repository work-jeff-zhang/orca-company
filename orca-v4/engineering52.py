"""Hand-authored small behavioral cases. All data below are artificial.
Columns: source file, actual test symbol, dispatch tier, assignment, challenge, expected integer vector.
"""
PINS={
    'MIORVIA':'9d17daf5c0c33778103ca0367cd3a3b0445cdff3',
    'SUT':'7ae84e685b9fa824fd94dc6198e6ff0d8b095b98',
    'MECHLENS':'e50e4090329230e3b3b361a5d0485ed96fe753ee',
    'IDP':'70eca00efa557fa1965d7b93ec66107d694a7413',
    'CHUANGZE':'9eb03d7bc82bc44817f18883832455d261966279',
}
HEALTH='apps/ios/MiorviaTests/HealthConnectorTests.swift'
WINDOW='crates/sut-core/src/analysis/agent_analysis_batch_fixed_window_tests.rs'
REPORT='crates/sut-core/src/analysis/report_fallback_tests.rs'
BUDGET='crates/sut-runtime/src/storage/sqlite/model_call_budget_tests.rs'
GATEWAY='apps/online-server/src/model_gateway/model_tests.rs'
GEOM='modules-rust/crates/mech-geom/tests/transform_tests.rs'
EVENT='modules-rust/crates/mech-runtime/tests/event_processing_tests.rs'
ORDER='modules-rust/crates/mech-runtime/tests/transition_ordering_tests.rs'
ARCHIVE='modules-rust/crates/mech-format/tests/archive_reader_tests.rs'
ADMIN='crates/embedded-idp-core/src/access/admin_tests.rs'
SIGNUP='crates/embedded-idp-core/src/access/registration_tests.rs'
MAPPING='apps/admin-web/src/features/imports/importMapping.test.mjs'
SUPPLY='apps/admin-web/src/features/supply/supplyHandoffReceiver.test.mjs'
STREAM='apps/admin-web/src/features/assistant/streamingProtocol.test.mjs'
POLL='apps/desktop-client/scripts/knob-polling.test.mjs'
RECEIPT='apps/admin-web/src/operations/finishedQualityReceipt.test.mjs'
S,N,C,K='simple','standard','complex','critical'
CASES={
'MIORVIA':[
(HEALTH,'testMergedAsleepDurationDeduplicatesOverlapsAndExcludesInBedAndAwake',N,'核对睡眠合并算法','仅合并睡眠区间并去重。入床0–90、睡眠5–35和25–65、清醒65–75、睡眠75–85，返回睡眠分钟数。',[70]),
(HEALTH,'testObserverRejectsExcessiveWindowEmptySelectionAndUnavailableDevice',N,'补充观察器边界测试','窗口超限、选择为空、设备不可用各自是独立错误。依次判断正常配置、仅空选、仅超限、仅设备不可用能否开始观测。',[1,0,0,0]),
(HEALTH,'testPrivacySetupRequestsOnlySelectedTypesWithoutQueryingHealthOrChangingScopeOnFailure',K,'审核隐私选择与失败恢复','当前仅睡眠，改为仅运动时请求失败。设置过程不得查询记录，失败须保留原范围。返回睡眠开启、运动开启、查询数。',[1,0,0]),
(HEALTH,'testUnavailableDeviceRecordsSyncFailure',N,'核对设备离线的同步状态','设备不可用须记录不可用状态并安排退避。返回覆盖是否完整、是否已安排退避。',[0,1]),
(HEALTH,'testCancelledReadDoesNotRecordLateQueryFailure',C,'排查取消后迟到的错误回调','读操作取消后才返回查询失败。取消后不能改变同步状态或发布观察结果。返回新增错误数、写入观察数。',[0,0]),
(HEALTH,'testInFlightReadIsExclusiveAndDiscardedAfterReactivation',C,'检查并发读取与重连','同时只允许一个读。第一个未完成又提交第二个，随后重新激活，旧结果失效。返回实际查询数、有效结果数。',[1,0]),
(HEALTH,'testAgentHealthScopedNativeSummaryIsNotCompleteAndCannotRouteToGateway',K,'核验隐私摘要的本地路由','受限的仅睡眠摘要只允许本地处理，不能声称全量覆盖。返回可送远端、覆盖完整、可附运动明细。',[0,0,0]),
(HEALTH,'testAgentHealthTemporaryQueryFailureIsNotReportedAsZero',S,'整理临时失败的显示说明','查询临时失败与成功返回空集合必须区分。依次判断这两次是否有依据显示运动次数为零。',[0,1]),
(HEALTH,'testAgentScopeNarrowsTheReadAndDoesNotRefreshTheWholeConnection',N,'检查局部查询影响范围','连接含睡眠和运动，单次仅请求睡眠且不得刷新整个连接。返回睡眠查询数、运动查询数、全局刷新数。',[1,0,0]),
('crates/miorvia-archive-wire/src/set_volume/tests.rs','writer_leaves_the_next_row_untouched_when_a_volume_fills',N,'检查分卷临界行','每卷最多3行，写满后下一行必须留给新卷。按序写7行，返回各非空卷行数。',[3,3,1])],
'SUT':[
(WINDOW,'accepts_requested_window_coverage_from_a_between_filter',N,'检查固定窗口覆盖','日期 between 1 和 14，双端含。派生覆盖查询须保留原过滤器，不叠加时间范围。返回含首日、含末日、是否追加时间范围。',[1,1,0]),
(WINDOW,'accepts_requested_window_coverage_from_inclusive_bounds',N,'核对窗口上下界','同一日期字段同时满足大于等于4和小于等于9。返回能否形成有界覆盖、包含天数。',[1,6]),
(WINDOW,'rejects_requested_window_coverage_from_a_one_sided_filter',S,'整理单边过滤说明','固定窗口必须同时有上下界。依次判断仅下界、仅上界、双端闭区间是否满足条件。',[0,0,1]),
(REPORT,'minimal_report_rejects_unknown_fallback_artifact_reference',N,'检查报告引用校验','只允许引用已接受的产物2和5，任一未知引用拒绝整份报告。判断引用[2,5]、[5,7]、[2]三份报告。',[1,0,1]),
(REPORT,'minimal_report_falls_back_to_narrative_when_rich_content_exceeds_bytes',C,'排查报告字节上限','富内容超限改纯叙述。上限8字节，内容为三个汉字，纯叙述为两个汉字，UTF8每字3字节。返回富内容字节数、最终字节数。',[9,6]),
(BUDGET,'accepts_a_valid_model_input_and_records_one_attempt',K,'核验模型调用预算记账','一次有效输入恰记一次尝试，原有4次，再接受1次。返回新增记录数、累计尝试数。',[1,5]),
(BUDGET,'invocation_reservation_and_envelope_limits_reject_without_inserting_input',N,'检查输入预留和信封限制','每次独立，有预留且大小至多8才落库。依次输入(无,4)、(有,9)、(有,8)，返回每次新增行数。',[0,0,1]),
(BUDGET,'run_egress_rejection_does_not_insert_the_input_manifest',K,'核验外发受阻时的事务边界','已有3条清单。外发被拒时不得插入，下一次允许且有效。返回两次操作后的清单条数。',[3,4]),
(GATEWAY,'keeps_full_chat_completion_endpoint',S,'整理完整端点说明','完整路径 /v1/chat/completions 应保持幂等。连续规范化两次，返回最终路径中 chat 和 completions 各出现几次。',[1,1]),
(GATEWAY,'expands_base_url_to_chat_completion_endpoint',N,'核对基础路径补全','基础路径 /v1 追加 /chat/completions，已补全则不再追加。返回新增路径段数、再次补全新增段数。',[2,0])],
'MECHLENS':[
(GEOM,'transform_composition_order_is_parent_then_child',N,'检查父子变换顺序','先应用子变换绕Z轴右手旋转90度，再应用父平移(10,0,0)。返回点(2,1,0)的最终坐标。',[9,2,0]),
(GEOM,'point_and_vector_transforms_are_distinct',N,'核对点和向量的平移','同一输入(1,2,3)分别作为点和方向，平移(3,4,5)。按点在前返回六个分量。',[4,6,8,1,2,3]),
(EVENT,'matching_event_triggers_transition',S,'整理状态转移示例','初始关闭，只有关闭接到激活才变为打开。连续两次激活，返回转移数、最终是否打开。',[1,1]),
(EVENT,'non_matching_event_produces_no_transition',N,'核对不匹配事件','初始关闭，只响应激活。依次输入取消、未知，返回轨迹长度、最终是否关闭。',[0,1]),
(EVENT,'guard_false_prevents_transition',N,'检查守卫为假的分支','匹配事件必须同时通过守卫才转移。初始关闭，两次激活守卫依次假、真。返回每步累计转移次数。',[0,1]),
(EVENT,'entry_exit_and_transition_actions_execute_in_documented_order',N,'检查状态机动作顺序','先离开旧状态，再做转移动作，最后进入新状态。动作编号为进入1、离开2、转移3，返回执行顺序。',[2,3,1]),
(EVENT,'emitted_events_are_queued_for_later_processing',C,'排查事件依赖链','首次事件1处理时发出事件2，必须入队稍后处理。每个事件均触发一次转移。返回轨迹顺序及最终转移总数。',[1,2,2]),
(ORDER,'higher_priority_transition_wins',N,'检查多个转移的优先级','同源同事件的三个有效转移优先级为1、5、3，数值高的胜出。返回获选序号及优先级。',[2,5]),
(ORDER,'equal_priority_resolves_by_declaration_order',N,'检查优先级平局','三个有效转移按声明顺序优先级为4、4、3，高者优先，同级先声明优先。返回获选序号。',[1]),
(ARCHIVE,'reader_prefers_nested_runtime_document_path_over_legacy_shortcut',C,'验证旧格式兼容性','新嵌套路径优先于旧快捷路径。两者都在时新值7旧值2，仅旧路径时旧值3。返回两次读取的值。',[7,3])],
'IDP':[
(ADMIN,'repeated_member_binding_keeps_version_join_time_and_grants_unchanged',N,'检查重复绑定的幂等性','成员版本4，加入日12，已有2项授予。重复相同绑定两次必须幂等。返回版本、加入日、授予数量。',[4,12,2]),
(ADMIN,'display_name_change_requires_platform_authority_and_atomic_audit',K,'核验改名权限及审计原子性','改名须平台许可且审计成功。依次独立判断(无许可,成功)、(有许可,失败)、(有许可,成功)能否保留新名称。',[0,0,1]),
(ADMIN,'authentication_freeze_is_versioned_revokes_sessions_and_unfreeze_does_not_restore_them',K,'检查身份认证冻结与恢复','冻结撤销全部会话，解冻不恢复旧会话。原有3个，冻结再解冻后新建1个。依次返回冻结后、解冻后、新建后的会话数。',[0,0,1]),
(ADMIN,'role_and_binding_lists_include_all_businesses_without_a_filter',S,'整理业务筛选说明','不指定业务须覆盖全部业务。甲2角色3绑定，乙1角色4绑定。返回无筛选时角色数、绑定数。',[3,7]),
(ADMIN,'permission_directory_queries_bound_category_filters_and_compound_cursors',K,'核对权限目录分页条件','复合游标绑定分类过滤条件。原查询为甲类。判断保持甲类、改成乙类、移除分类限制能否复用。',[1,0,0]),
(ADMIN,'administrator_snapshot_is_platform_authorized_and_never_creates_membership',K,'核验权限快照的只读行为','快照要求平台许可且不创建成员。无许可读一次，有许可读两次。返回成功读取数、创建成员数。',[2,0]),
(ADMIN,'tenant_management_queries_require_platform_authority_and_bind_search_cursors',K,'核对租户查询权限和搜索条件','管理查询需平台许可，翻页必须保持搜索词。判断有许可同词、无许可同词、有许可换词能否继续。',[1,0,0]),
(ADMIN,'new_tenant_administrator_duplicate_email_and_audit_failure_leave_no_partial_state',C,'排查批量建档的异常恢复','每次独立事务同时建组织和管理员。邮箱重复或审计失败均完整撤销。三次分别为重复、正常、审计失败，返回新增组织数和管理员数。',[1,1]),
(SIGNUP,'verification_stays_bound_to_original_registration_tenant',K,'核验跨租户注册归属','验证固定归属最初注册的组织。最初为组织2，后来默认改为3。返回验证归属编号、是否移到3。',[2,0]),
(SIGNUP,'verification_failures_roll_back_account_and_code_activation',K,'检查注册失败时的回滚','账号激活与验证码启用同一事务。账号步骤成功后验证码启用失败。返回最终激活账号数和启用验证码数。',[0,0])],
'CHUANGZE':[
(MAPPING,'模板按表头而不是列序套用',N,'核对导入模板列重排','模板字段依次料号、数量、单位，实际列依次单位、料号、数量。按表头匹配，返回模板字段对应的实际列号。',[2,3,1]),
(MAPPING,'重复或公式表头不会自动套用',N,'检查表头自动映射','重复名和公式表头均不能自动应用。判断唯一文本、重复文本、公式能否自动应用。',[1,0,0]),
(MAPPING,'未映射的重名表头只提示核对，不阻断其它唯一列保存模板',S,'整理未映射列提示','唯一必填列已映射，两个重名可选列未映射。未选的重名只提示。返回是否提示、是否可保存。',[1,1]),
(SUPPLY,'接入必须已有明确供应商、日期、单号，不能代生成单号',N,'核对供货接入前置条件','供应商、日期、单号均必需且不得代填。判断仅无单号、齐全、仅无日期能否接入。',[0,1,0]),
(SUPPLY,'接入拒绝多列、缺列、重排、公式及带空白的非精确七列表头',N,'检查固定七列表头','只允许精确七列表头。依次判断正确原表、互换两列、末列尾空格、少一列、额外一列。',[1,0,0,0,0]),
(STREAM,'text is delivered while final persisted result is still pending; fragmented UTF8 and CRLF survive',C,'排查分片与异步落库','一条预览含一个汉字的三个UTF8字节，跨包后又拆分行尾。完整行到达后即可显示，持久化仍未完成。返回完整汉字数、能否预览、能否宣告最终成功。',[1,1,0]),
(POLL,'background windows make no requests and a failed request backs off',N,'核对后台窗口退避','后台不请求，前台一次失败后退避期不重试。后台三次触发，前台一次失败，退避期间再触发两次。返回后台请求数、总请求数。',[0,1]),
(POLL,'focus resume keeps one request in flight and retains the captured context',C,'排查并发轮询与焦点恢复','上下文1发起请求，未完成时切换到2并重复聚焦，不允许并发，回包保留发起时上下文。返回首包到达前总请求数、首包上下文号。',[1,1]),
(RECEIPT,'quality recovery accepts the matching complete backend receipt with exact decimal normalization',N,'核对质检回执精度','完整回执按精确十进制值比较。原值1.200，判断1.2、1.2000、1.2001是否相等。',[1,1,0]),
(RECEIPT,'quality recovery retains original request for partial, crossed or corrupted successful responses',C,'核查质检回执异常恢复','仅完整同单且内容正确的回执可清除原请求。分别返回部分回执、串单回执、损坏回执、完整匹配时是否保留请求。',[1,1,1,0])],
}
