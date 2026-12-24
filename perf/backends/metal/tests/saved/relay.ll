; ModuleID = 'relay.metal'
source_filename = "relay.metal"
target datalayout = "e-p:64:64:64-i1:8:8-i8:8:8-i16:16:16-i32:32:32-i64:64:64-f32:32:32-f64:64:64-v16:16:16-v24:32:32-v32:32:32-v48:64:64-v64:64:64-v96:128:128-v128:128:128-v192:256:256-v256:256:256-v512:512:512-v1024:1024:1024-n8:16:32"
target triple = "air64-apple-macosx15.0.0"

; Function Attrs: convergent mustprogress nounwind
define void @smooth(float addrspace(1)* nocapture noundef readonly "air-buffer-no-alias" %0, float addrspace(1)* nocapture noundef writeonly "air-buffer-no-alias" %1, i32 noundef %2) local_unnamed_addr #0 !dbg !32 {
  %4 = zext i32 %2 to i64, !dbg !34
  %5 = getelementptr inbounds float, float addrspace(1)* %0, i64 %4, !dbg !34
  %6 = load float, float addrspace(1)* %5, align 4, !dbg !34, !tbaa !35, !alias.scope !39, !noalias !42
  br label %9, !dbg !44

7:                                                ; preds = %9
  %8 = getelementptr inbounds float, float addrspace(1)* %1, i64 %4, !dbg !45
  store float %13, float addrspace(1)* %8, align 4, !dbg !46, !tbaa !35, !alias.scope !42, !noalias !39
  ret void, !dbg !47

9:                                                ; preds = %3, %9
  %10 = phi i32 [ 0, %3 ], [ %14, %9 ]
  %11 = phi float [ %6, %3 ], [ %13, %9 ]
  %12 = fmul fast float %11, 7.500000e-01, !dbg !48
  %13 = fadd fast float %12, 1.250000e-01, !dbg !49
  tail call void @air.wg.barrier(i32 2, i32 1) #2, !dbg !50
  %14 = add nuw nsw i32 %10, 1, !dbg !54
  %15 = icmp eq i32 %14, 64, !dbg !55
  br i1 %15, label %7, label %9, !dbg !44, !llvm.loop !56
}

; Function Attrs: convergent mustprogress nounwind willreturn
declare void @air.wg.barrier(i32, i32) local_unnamed_addr #1

attributes #0 = { convergent mustprogress nounwind "approx-func-fp-math"="true" "frame-pointer"="all" "min-legal-vector-width"="0" "no-builtins" "no-infs-fp-math"="true" "no-nans-fp-math"="true" "no-signed-zeros-fp-math"="true" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "unsafe-fp-math"="true" }
attributes #1 = { convergent mustprogress nounwind willreturn }
attributes #2 = { convergent nounwind willreturn }

!llvm.module.flags = !{!0, !1, !2, !3, !4, !5, !6, !7, !8, !9, !10}
!llvm.dbg.cu = !{!11}
!air.kernel = !{!19}
!air.compile_options = !{!25, !26, !27}
!llvm.ident = !{!28}
!air.version = !{!29}
!air.language_version = !{!30}
!air.source_file_name = !{!31}

!0 = !{i32 2, !"SDK Version", [2 x i32] [i32 15, i32 1]}
!1 = !{i32 7, !"Dwarf Version", i32 4}
!2 = !{i32 2, !"Debug Info Version", i32 3}
!3 = !{i32 1, !"wchar_size", i32 4}
!4 = !{i32 7, !"frame-pointer", i32 2}
!5 = !{i32 7, !"air.max_device_buffers", i32 31}
!6 = !{i32 7, !"air.max_constant_buffers", i32 31}
!7 = !{i32 7, !"air.max_threadgroup_buffers", i32 31}
!8 = !{i32 7, !"air.max_textures", i32 128}
!9 = !{i32 7, !"air.max_read_write_textures", i32 8}
!10 = !{i32 7, !"air.max_samplers", i32 16}
!11 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !12, producer: "Apple metal version 32023.368 (metalfe-32023.368)", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, imports: !13, splitDebugInlining: false, nameTableKind: None, sysroot: "/Xcode/sdk", sdk: "MacOSX.sdk")
!12 = !DIFile(filename: "relay.metal", directory: "/work")
!13 = !{!14, !17}
!14 = !DIImportedEntity(tag: DW_TAG_imported_declaration, scope: !11, entity: !15, file: !16, line: 1)
!15 = !DIModule(scope: null, name: "metal_types", includePath: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal")
!16 = !DIFile(filename: "<built-in>", directory: "/work")
!17 = !DIImportedEntity(tag: DW_TAG_imported_declaration, scope: !11, entity: !18, file: !12, line: 1)
!18 = !DIModule(scope: null, name: "metal_stdlib", includePath: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal")
!19 = !{void (float addrspace(1)*, float addrspace(1)*, i32)* @smooth, !20, !21}
!20 = !{}
!21 = !{!22, !23, !24}
!22 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"float", !"air.arg_name", !"in"}
!23 = !{i32 1, !"air.buffer", !"air.location_index", i32 1, i32 1, !"air.read_write", !"air.address_space", i32 1, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"float", !"air.arg_name", !"out"}
!24 = !{i32 2, !"air.thread_position_in_grid", !"air.arg_type_name", !"uint", !"air.arg_name", !"i"}
!25 = !{!"air.compile.denorms_disable"}
!26 = !{!"air.compile.fast_math_enable"}
!27 = !{!"air.compile.framebuffer_fetch_enable"}
!28 = !{!"Apple metal version 32023.368 (metalfe-32023.368)"}
!29 = !{i32 2, i32 7, i32 0}
!30 = !{!"Metal", i32 3, i32 2, i32 0}
!31 = !{!"/work/relay.metal"}
!32 = distinct !DISubprogram(name: "smooth", scope: !12, file: !12, line: 4, type: !33, scopeLine: 4, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!33 = !DISubroutineType(types: !20)
!34 = !DILocation(line: 5, column: 15, scope: !32)
!35 = !{!36, !36, i64 0}
!36 = !{!"float", !37, i64 0}
!37 = !{!"omnipotent char", !38, i64 0}
!38 = !{!"Simple C++ TBAA"}
!39 = !{!40}
!40 = distinct !{!40, !41, !"air-alias-scope-arg(0)"}
!41 = distinct !{!41, !"air-alias-scopes(smooth)"}
!42 = !{!43}
!43 = distinct !{!43, !41, !"air-alias-scope-arg(1)"}
!44 = !DILocation(line: 6, column: 5, scope: !32)
!45 = !DILocation(line: 10, column: 5, scope: !32)
!46 = !DILocation(line: 10, column: 12, scope: !32)
!47 = !DILocation(line: 11, column: 1, scope: !32)
!48 = !DILocation(line: 7, column: 15, scope: !32)
!49 = !DILocation(line: 7, column: 23, scope: !32)
!50 = !DILocation(line: 67, column: 3, scope: !51, inlinedAt: !53)
!51 = distinct !DISubprogram(name: "threadgroup_barrier", scope: !52, file: !52, line: 65, type: !33, scopeLine: 66, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!52 = !DIFile(filename: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal/metal_compute", directory: "")
!53 = distinct !DILocation(line: 8, column: 9, scope: !32)
!54 = !DILocation(line: 6, column: 40, scope: !32)
!55 = !DILocation(line: 6, column: 30, scope: !32)
!56 = distinct !{!56, !44, !57, !58}
!57 = !DILocation(line: 9, column: 5, scope: !32)
!58 = !{!"llvm.loop.mustprogress"}
