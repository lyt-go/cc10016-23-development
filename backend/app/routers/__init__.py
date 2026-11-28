"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import cross_module, patrol_shift, resource

# patrol_shift 的 /api/patrol-shift 是单段固定路径，必须排在
# resource 的 /api/{module} 动态路由之前，否则会被当成未知模块。
ROUTERS = [patrol_shift, resource, cross_module]
