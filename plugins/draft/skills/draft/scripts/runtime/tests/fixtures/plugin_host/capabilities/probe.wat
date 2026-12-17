;; 只供静态发现验收；任何执行都是测试错误。
(module
  (memory (export "memory") 1)
  (func (export "run") (result i32) unreachable)
)
