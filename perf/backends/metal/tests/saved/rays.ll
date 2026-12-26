; ModuleID = 'rays.metal'
source_filename = "rays.metal"
target datalayout = "e-p:64:64:64-i1:8:8-i8:8:8-i16:16:16-i32:32:32-i64:64:64-f32:32:32-f64:64:64-v16:16:16-v24:32:32-v32:32:32-v48:64:64-v64:64:64-v96:128:128-v128:128:128-v192:256:256-v256:256:256-v512:512:512-v1024:1024:1024-n8:16:32"
target triple = "air64-apple-macosx15.0.0"

; Function Attrs: argmemonly mustprogress nofree nosync nounwind writeonly
define void @march(float addrspace(1)* nocapture noundef writeonly "air-buffer-no-alias" %0, i32 noundef %1) local_unnamed_addr #0 !dbg !31 {
  %3 = lshr i32 %1, 16, !dbg !33
  %4 = xor i32 %3, %1, !dbg !36
  %5 = mul i32 %4, 73244475, !dbg !37
  %6 = lshr i32 %5, 16, !dbg !38
  %7 = xor i32 %6, %5, !dbg !39
  %8 = mul i32 %7, 73244475, !dbg !40
  %9 = lshr i32 %8, 16, !dbg !41
  %10 = xor i32 %9, %8, !dbg !42
  %11 = and i32 %10, 255, !dbg !43
  %12 = and i32 %1, 1023, !dbg !44
  %13 = tail call fast float @air.convert.f.f32.u.i32(i32 %12) #2, !dbg !45
  %14 = fmul fast float %13, 0x3F50624DE0000000, !dbg !46
  br label %18, !dbg !47

15:                                               ; preds = %18
  %16 = zext i32 %1 to i64, !dbg !48
  %17 = getelementptr inbounds float, float addrspace(1)* %0, i64 %16, !dbg !48
  store float %23, float addrspace(1)* %17, align 4, !dbg !49, !tbaa !50, !alias.scope !54
  ret void, !dbg !57

18:                                               ; preds = %2, %18
  %19 = phi i32 [ 0, %2 ], [ %24, %18 ]
  %20 = phi float [ %14, %2 ], [ %23, %18 ]
  %21 = fmul fast float %20, 0x3F50624DE0000000, !dbg !58
  %22 = fadd fast float %21, 0x3FEFF7CEE0000000
  %23 = fmul fast float %22, %20, !dbg !59
  %24 = add nuw nsw i32 %19, 1, !dbg !60
  %25 = icmp eq i32 %19, %11, !dbg !61
  br i1 %25, label %15, label %18, !dbg !47, !llvm.loop !62
}

; Function Attrs: mustprogress nofree nosync nounwind readnone willreturn
declare float @air.convert.f.f32.u.i32(i32) local_unnamed_addr #1

attributes #0 = { argmemonly mustprogress nofree nosync nounwind writeonly "approx-func-fp-math"="true" "frame-pointer"="all" "min-legal-vector-width"="0" "no-builtins" "no-infs-fp-math"="true" "no-nans-fp-math"="true" "no-signed-zeros-fp-math"="true" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "unsafe-fp-math"="true" }
attributes #1 = { mustprogress nofree nosync nounwind readnone willreturn }
attributes #2 = { nounwind readnone willreturn }

!llvm.module.flags = !{!0, !1, !2, !3, !4, !5, !6, !7, !8, !9, !10}
!llvm.dbg.cu = !{!11}
!air.kernel = !{!19}
!air.compile_options = !{!24, !25, !26}
!llvm.ident = !{!27}
!air.version = !{!28}
!air.language_version = !{!29}
!air.source_file_name = !{!30}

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
!12 = !DIFile(filename: "rays.metal", directory: "/work")
!13 = !{!14, !17}
!14 = !DIImportedEntity(tag: DW_TAG_imported_declaration, scope: !11, entity: !15, file: !16, line: 1)
!15 = !DIModule(scope: null, name: "metal_types", includePath: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal")
!16 = !DIFile(filename: "<built-in>", directory: "/work")
!17 = !DIImportedEntity(tag: DW_TAG_imported_declaration, scope: !11, entity: !18, file: !12, line: 1)
!18 = !DIModule(scope: null, name: "metal_stdlib", includePath: "/Xcode/usr/metal/32023/lib/clang/32023.368/include/metal")
!19 = !{void (float addrspace(1)*, i32)* @march, !20, !21}
!20 = !{}
!21 = !{!22, !23}
!22 = !{i32 0, !"air.buffer", !"air.location_index", i32 0, i32 1, !"air.read_write", !"air.address_space", i32 1, !"air.arg_type_size", i32 4, !"air.arg_type_align_size", i32 4, !"air.arg_type_name", !"float", !"air.arg_name", !"depth"}
!23 = !{i32 1, !"air.thread_position_in_grid", !"air.arg_type_name", !"uint", !"air.arg_name", !"i"}
!24 = !{!"air.compile.denorms_disable"}
!25 = !{!"air.compile.fast_math_enable"}
!26 = !{!"air.compile.framebuffer_fetch_enable"}
!27 = !{!"Apple metal version 32023.368 (metalfe-32023.368)"}
!28 = !{i32 2, i32 7, i32 0}
!29 = !{!"Metal", i32 3, i32 2, i32 0}
!30 = !{!"/work/rays.metal"}
!31 = distinct !DISubprogram(name: "march", scope: !12, file: !12, line: 8, type: !32, scopeLine: 8, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!32 = !DISubroutineType(types: !20)
!33 = !DILocation(line: 5, column: 12, scope: !34, inlinedAt: !35)
!34 = distinct !DISubprogram(name: "scramble", scope: !12, file: !12, line: 4, type: !32, scopeLine: 4, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagLocalToUnit | DISPFlagDefinition | DISPFlagOptimized, unit: !11, retainedNodes: !20)
!35 = distinct !DILocation(line: 10, column: 23, scope: !31)
!36 = !DILocation(line: 5, column: 7, scope: !34, inlinedAt: !35)
!37 = !DILocation(line: 5, column: 21, scope: !34, inlinedAt: !35)
!38 = !DILocation(line: 5, column: 43, scope: !34, inlinedAt: !35)
!39 = !DILocation(line: 5, column: 38, scope: !34, inlinedAt: !35)
!40 = !DILocation(line: 5, column: 52, scope: !34, inlinedAt: !35)
!41 = !DILocation(line: 5, column: 81, scope: !34, inlinedAt: !35)
!42 = !DILocation(line: 5, column: 76, scope: !34, inlinedAt: !35)
!43 = !DILocation(line: 10, column: 35, scope: !31)
!44 = !DILocation(line: 11, column: 23, scope: !31)
!45 = !DILocation(line: 11, column: 21, scope: !31)
!46 = !DILocation(line: 11, column: 31, scope: !31)
!47 = !DILocation(line: 12, column: 5, scope: !31)
!48 = !DILocation(line: 14, column: 5, scope: !31)
!49 = !DILocation(line: 14, column: 14, scope: !31)
!50 = !{!51, !51, i64 0}
!51 = !{!"float", !52, i64 0}
!52 = !{!"omnipotent char", !53, i64 0}
!53 = !{!"Simple C++ TBAA"}
!54 = !{!55}
!55 = distinct !{!55, !56, !"air-alias-scope-arg(0)"}
!56 = distinct !{!56, !"air-alias-scopes(march)"}
!57 = !DILocation(line: 15, column: 1, scope: !31)
!58 = !DILocation(line: 13, column: 37, scope: !31)
!59 = !DILocation(line: 13, column: 24, scope: !31)
!60 = !DILocation(line: 12, column: 34, scope: !31)
!61 = !DILocation(line: 12, column: 24, scope: !31)
!62 = distinct !{!62, !47, !63, !64}
!63 = !DILocation(line: 13, column: 39, scope: !31)
!64 = !{!"llvm.loop.mustprogress"}
