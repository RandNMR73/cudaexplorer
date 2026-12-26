; ModuleID = 'mixed.metal'
source_filename = "mixed.metal"
target datalayout = "e-p:64:64:64-i1:8:8-i8:8:8-i16:16:16-i32:32:32-i64:64:64-f32:32:32-f64:64:64-v16:16:16-v24:32:32-v32:32:32-v48:64:64-v64:64:64-v96:128:128-v128:128:128-v192:256:256-v256:256:256-v512:512:512-v1024:1024:1024-n8:16:32"
target triple = "air64-apple-macosx15.0.0"

%"struct.metal::_atomic" = type { i32 }

; Function Attrs: convergent mustprogress nounwind
define void @mixed(float addrspace(1)* nocapture noundef "air-buffer-no-alias" %0, i32 addrspace(1)* nocapture noundef readonly "air-buffer-no-alias" %1, i32 addrspace(2)* nocapture noundef readonly align 4 dereferenceable(4) "air-buffer-no-alias" %2, %"struct.metal::_atomic" addrspace(1)* nocapture noundef "air-buffer-no-alias" %3, float addrspace(3)* nocapture noundef "air-buffer-no-alias" %4, i32 noundef %5, i32 noundef %6) local_unnamed_addr #0 !dbg !37 {
  %8 = tail call fast float @air.convert.f.f32.u.i32(i32 %5) #4, !dbg !39
  %9 = and i32 %6, 7, !dbg !40
  %10 = zext i32 %9 to i64, !dbg !41
  %11 = getelementptr inbounds float, float addrspace(3)* %4, i64 %10, !dbg !41
  store float %8, float addrspace(3)* %11, align 4, !dbg !42, !tbaa !43, !alias.scope !47, !noalias !50
  tail call void @air.wg.barrier(i32 2, i32 1) #5, !dbg !55
  %12 = zext i32 %5 to i64
  %13 = getelementptr inbounds i32, i32 addrspace(1)* %1, i64 %12
  %14 = load i32, i32 addrspace(1)* %13, align 4, !tbaa !59, !alias.scope !61, !noalias !62
  %15 = urem i32 %14, 50
  %16 = icmp eq i32 %15, 0, !dbg !63
  br i1 %16, label %19, label %17, !dbg !64

17:                                               ; preds = %7
  %18 = load i32, i32 addrspace(2)* %2, align 4, !tbaa !59, !alias.scope !65, !noalias !66
  br label %33, !dbg !64

19:                                               ; preds = %50, %7
  %20 = phi float [ 0.000000e+00, %7 ], [ %51, %50 ], !dbg !67
  %21 = phi i32 [ %5, %7 ], [ %55, %50 ], !dbg !67
  %22 = and i32 %21, 15, !dbg !68
  %23 = zext i32 %22 to i64, !dbg !69
  %24 = getelementptr inbounds %"struct.metal::_atomic", %"struct.metal::_atomic" addrspace(1)* %3, i64 %23, i32 0, !dbg !70
  %25 = tail call i32 @air.atomic.global.add.u.i32(i32 addrspace(1)* nocapture %24, i32 1, i32 0, i32 2, i1 true) #6, !dbg !74
  %26 = add i32 %6, 1, !dbg !75
  %27 = and i32 %26, 7, !dbg !76
  %28 = zext i32 %27 to i64, !dbg !77
  %29 = getelementptr inbounds float, float addrspace(3)* %4, i64 %28, !dbg !77
  %30 = load float, float addrspace(3)* %29, align 4, !dbg !77, !tbaa !43, !alias.scope !47, !noalias !50
  %31 = fadd fast float %30, %20, !dbg !78
  %32 = getelementptr inbounds float, float addrspace(1)* %0, i64 %12, !dbg !79
  store float %31, float addrspace(1)* %32, align 4, !dbg !80, !tbaa !43, !alias.scope !81, !noalias !82
  ret void, !dbg !83

33:                                               ; preds = %17, %50
  %34 = phi i32 [ 0, %17 ], [ %56, %50 ]
  %35 = phi i32 [ %5, %17 ], [ %55, %50 ]
  %36 = phi float [ 0.000000e+00, %17 ], [ %51, %50 ]
  %37 = zext i32 %35 to i64, !dbg !84
  %38 = getelementptr inbounds float, float addrspace(1)* %0, i64 %37, !dbg !84
  %39 = load float, float addrspace(1)* %38, align 4, !dbg !84, !tbaa !43, !alias.scope !81, !noalias !82
  %40 = tail call fast float @air.fast_sin.f32(float %36) #4, !dbg !85
  %41 = fmul fast float %39, 2.000000e+00, !dbg !91
  %42 = fmul fast float %41, %40, !dbg !92
  %43 = fadd fast float %42, %36, !dbg !93
  %44 = fcmp fast ogt float %43, 3.000000e+00, !dbg !94
  br i1 %44, label %45, label %50, !dbg !95

45:                                               ; preds = %33
  %46 = add i32 %34, 3, !dbg !96
  %47 = tail call fast float @air.fast_sqrt.f32(float %43) #4, !dbg !97
  %48 = tail call fast float @air.convert.f.f32.u.i32(i32 %46) #4, !dbg !100
  %49 = fdiv fast float %47, %48, !dbg !101
  br label %50, !dbg !102

50:                                               ; preds = %45, %33
  %51 = phi float [ %49, %45 ], [ %43, %33 ], !dbg !67
  %52 = urem i32 %35, %18, !dbg !103
  %53 = zext i32 %52 to i64, !dbg !104
  %54 = getelementptr inbounds i32, i32 addrspace(1)* %1, i64 %53, !dbg !104
  %55 = load i32, i32 addrspace(1)* %54, align 4, !dbg !104, !tbaa !59, !alias.scope !61, !noalias !62
  %56 = add nuw i32 %34, 1, !dbg !105
  %57 = icmp ult i32 %56, %15, !dbg !63
  br i1 %57, label %33, label %19, !dbg !64, !llvm.loop !106
}

; Function Attrs: mustprogress nofree nosync nounwind readnone willreturn
declare float @air.convert.f.f32.u.i32(i32) local_unnamed_addr #1

; Function Attrs: convergent mustprogress nounwind willreturn
declare void @air.wg.barrier(i32, i32) local_unnamed_addr #2

; Function Attrs: mustprogress nofree nosync nounwind readnone willreturn
declare float @air.fast_sin.f32(float) local_unnamed_addr #1

; Function Attrs: mustprogress nofree nosync nounwind readnone willreturn
declare float @air.fast_sqrt.f32(float) local_unnamed_addr #1

; Function Attrs: mustprogress nounwind willreturn
declare i32 @air.atomic.global.add.u.i32(i32 addrspace(1)* nocapture, i32, i32, i32, i1) local_unnamed_addr #3

attributes #0 = { convergent mustprogress nounwind "approx-func-fp-math"="true" "frame-pointer"="all" "min-legal-vector-width"="0" "no-builtins" "no-infs-fp-math"="true" "no-nans-fp-math"="true" "no-signed-zeros-fp-math"="true" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "unsafe-fp-math"="true" }
attributes #1 = { mustprogress nofree nosync nounwind readnone willreturn }
attributes #2 = { convergent mustprogress nounwind willreturn }
attributes #3 = { mustprogress nounwind willreturn }
attributes #4 = { nounwind readnone willreturn }
attributes #5 = { convergent nounwind willreturn }
attributes #6 = { nounwind willreturn }

!llvm.module.flags = !{!0, !1, !2, !3, !4, !5, !6, !7, !8, !9, !10}
!llvm.dbg.cu = !{!11}
!air.kernel = !{!19}
!air.compile_options = !{!30, !31, !32}
!llvm.ident = !{!33}
!air.version = !{!34}
!air.language_version = !{!35}
!air.source_file_name = !{!36}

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
!12 = !DIFile(filename: "mixed.metal", directory: "/work")
!13 = !{!14, !17}
!14 = !DIImportedEntity(tag: DW_TAG_imported_declaration, scope: !11, entity: !15, file: !16, line: 1)
!15 = !DIModule(scope: null, name: "metal_types", includePath: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal")
!16 = !DIFile(filename: "<built-in>", directory: "/work")
!17 = !DIImportedEntity(tag: DW_TAG_imported_declaration, scope: !11, entity: !18, file: !12, line: 1)
!18 = !DIModule(scope: null, name: "metal_stdlib", includePath: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal")
!19 = !{void (float addrspace(1)*, i32 addrspace(1)*, i32 addrspace(2)*, %"struct.metal::_atomic" addrspace(1)*, float addrspace(3)*, i32, i32)* @mixed, !20, !21}
!20 = !{}
!21 = !{!22, !23, !24, !25, !27, !28, !29}
!22 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read_write", !"air.address_space", i32 1, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"float", !"air.arg_name", !"y"}
!23 = !{i32 1, !"air.buffer", !"air.location_index", i32 1, i32 1, !"air.read", !"air.address_space", i32 1, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"uint", !"air.arg_name", !"next"}
!24 = !{i32 2, !"air.buffer", !"air.buffer_size", i32 4, !"air.location_index", i32 2, i32 1, !"air.read", !"air.address_space", i32 2, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"uint", !"air.arg_name", !"n"}
!25 = !{i32 3, !"air.buffer", !"air.location_index", i32 3, i32 1, !"air.read_write", !"air.address_space", i32 1, !"air.struct_type_info", !26, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"metal::_atomic", !"air.arg_name", !"hits"}
!26 = !{i32 0, i32 4, i32 0, !"uint", !"__s"}
!27 = !{i32 4, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read_write", !"air.address_space", i32 3, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"float", !"air.arg_name", !"near"}
!28 = !{i32 5, !"air.thread_position_in_grid", !"air.arg_type_name", !"uint", !"air.arg_name", !"i"}
!29 = !{i32 6, !"air.thread_index_in_threadgroup", !"air.arg_type_name", !"uint", !"air.arg_name", !"l"}
!30 = !{!"air.compile.denorms_disable"}
!31 = !{!"air.compile.fast_math_enable"}
!32 = !{!"air.compile.framebuffer_fetch_enable"}
!33 = !{!"Apple metal version 32023.368 (metalfe-32023.368)"}
!34 = !{i32 2, i32 7, i32 0}
!35 = !{!"Metal", i32 3, i32 2, i32 0}
!36 = !{!"/work/mixed.metal"}
!37 = distinct !DISubprogram(name: "mixed", scope: !12, file: !12, line: 8, type: !38, scopeLine: 9, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!38 = !DISubroutineType(types: !20)
!39 = !DILocation(line: 12, column: 25, scope: !37)
!40 = !DILocation(line: 12, column: 12, scope: !37)
!41 = !DILocation(line: 12, column: 5, scope: !37)
!42 = !DILocation(line: 12, column: 17, scope: !37)
!43 = !{!44, !44, i64 0}
!44 = !{!"float", !45, i64 0}
!45 = !{!"omnipotent char", !46, i64 0}
!46 = !{!"Simple C++ TBAA"}
!47 = !{!48}
!48 = distinct !{!48, !49, !"air-alias-scope-arg(4)"}
!49 = distinct !{!49, !"air-alias-scopes(mixed)"}
!50 = !{!51, !52, !53, !54}
!51 = distinct !{!51, !49, !"air-alias-scope-arg(0)"}
!52 = distinct !{!52, !49, !"air-alias-scope-arg(1)"}
!53 = distinct !{!53, !49, !"air-alias-scope-arg(2)"}
!54 = distinct !{!54, !49, !"air-alias-scope-arg(3)"}
!55 = !DILocation(line: 67, column: 3, scope: !56, inlinedAt: !58)
!56 = distinct !DISubprogram(name: "threadgroup_barrier", scope: !57, file: !57, line: 65, type: !38, scopeLine: 66, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!57 = !DIFile(filename: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal/metal_compute", directory: "")
!58 = distinct !DILocation(line: 13, column: 5, scope: !37)
!59 = !{!60, !60, i64 0}
!60 = !{!"int", !45, i64 0}
!61 = !{!52}
!62 = !{!51, !53, !54, !48}
!63 = !DILocation(line: 14, column: 24, scope: !37)
!64 = !DILocation(line: 14, column: 5, scope: !37)
!65 = !{!53}
!66 = !{!51, !52, !54, !48}
!67 = !DILocation(line: 0, scope: !37)
!68 = !DILocation(line: 20, column: 40, scope: !37)
!69 = !DILocation(line: 20, column: 32, scope: !37)
!70 = !DILocation(line: 502, column: 53, scope: !71, inlinedAt: !73)
!71 = distinct !DISubprogram(name: "atomic_fetch_add_explicit<unsigned int, int, void>", scope: !72, file: !72, line: 493, type: !38, scopeLine: 501, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!72 = !DIFile(filename: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal/metal_atomic", directory: "")
!73 = distinct !DILocation(line: 20, column: 5, scope: !37)
!74 = !DILocation(line: 502, column: 10, scope: !71, inlinedAt: !73)
!75 = !DILocation(line: 21, column: 24, scope: !37)
!76 = !DILocation(line: 21, column: 29, scope: !37)
!77 = !DILocation(line: 21, column: 16, scope: !37)
!78 = !DILocation(line: 21, column: 14, scope: !37)
!79 = !DILocation(line: 21, column: 5, scope: !37)
!80 = !DILocation(line: 21, column: 10, scope: !37)
!81 = !{!51}
!82 = !{!52, !53, !54, !48}
!83 = !DILocation(line: 22, column: 1, scope: !37)
!84 = !DILocation(line: 15, column: 14, scope: !37)
!85 = !DILocation(line: 4809, column: 10, scope: !86, inlinedAt: !88)
!86 = distinct !DISubprogram(name: "sin", scope: !87, file: !87, line: 4807, type: !38, scopeLine: 4808, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!87 = !DIFile(filename: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal/metal_math", directory: "")
!88 = distinct !DILocation(line: 5, column: 12, scope: !89, inlinedAt: !90)
!89 = distinct !DISubprogram(name: "bend", scope: !12, file: !12, line: 4, type: !38, scopeLine: 4, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagLocalToUnit | DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!90 = distinct !DILocation(line: 15, column: 22, scope: !37)
!91 = !DILocation(line: 5, column: 19, scope: !89, inlinedAt: !90)
!92 = !DILocation(line: 15, column: 20, scope: !37)
!93 = !DILocation(line: 15, column: 11, scope: !37)
!94 = !DILocation(line: 16, column: 15, scope: !37)
!95 = !DILocation(line: 16, column: 13, scope: !37)
!96 = !DILocation(line: 17, column: 35, scope: !37)
!97 = !DILocation(line: 4827, column: 10, scope: !98, inlinedAt: !99)
!98 = distinct !DISubprogram(name: "sqrt", scope: !87, file: !87, line: 4825, type: !38, scopeLine: 4826, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!99 = distinct !DILocation(line: 17, column: 17, scope: !37)
!100 = !DILocation(line: 17, column: 33, scope: !37)
!101 = !DILocation(line: 17, column: 25, scope: !37)
!102 = !DILocation(line: 17, column: 13, scope: !37)
!103 = !DILocation(line: 18, column: 22, scope: !37)
!104 = !DILocation(line: 18, column: 14, scope: !37)
!105 = !DILocation(line: 14, column: 41, scope: !37)
!106 = distinct !{!106, !64, !107, !108}
!107 = !DILocation(line: 19, column: 5, scope: !37)
!108 = !{!"llvm.loop.mustprogress"}
