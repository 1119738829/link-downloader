package fsutil

import (
	"golang.org/x/sys/unix"
	"os"
)

// 安卓也使用 Linux 的原子防覆盖改名。文件系统不支持时保留临时文件并返回错误。
func RenameNew(src, dst string) error {
	if err := unix.Renameat2(unix.AT_FDCWD, src, unix.AT_FDCWD, dst, unix.RENAME_NOREPLACE); err != nil {
		return &os.LinkError{Op: "rename", Old: src, New: dst, Err: err}
	}
	return nil
}
