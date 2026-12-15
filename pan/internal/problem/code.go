// Package problem 为请求和队列提供相同的错误编号。提示文字只用于展示。
package problem

import (
	"context"
	"errors"
	"net"

	"pandl/internal/account"
	"pandl/internal/engine"
	"pandl/internal/share"
)

const (
	Login        = "login_required"
	LoginExpired = "login_expired"
	API          = "api_required"
	Session      = "session_expired"
	Proxy        = "proxy"
)

type marked struct {
	code string
	error
}

func (e *marked) Unwrap() error         { return e.error }
func With(code string, err error) error { return &marked{code, err} }

func Code(err error) string {
	var tagged *marked
	var ne *engine.NetError
	var network net.Error
	var password *share.PasswordError
	var http *engine.HTTPError
	switch {
	case err == nil:
		return ""
	case errors.Is(err, context.Canceled):
		return "cancelled"
	case errors.As(err, &tagged):
		return tagged.code
	case errors.Is(err, account.ErrExpired):
		return LoginExpired
	case account.NeedsLogin(err):
		return Login
	case errors.Is(err, share.ErrNotFound):
		return "not_found"
	case errors.As(err, &password):
		return "password_required"
	case errors.Is(err, engine.ErrFull):
		return "disk_full"
	case errors.As(err, &ne) && ne.Proxy:
		return Proxy
	case errors.As(err, &http):
		return "http"
	case errors.As(err, &network) || ne != nil:
		return "network"
	default:
		return "other"
	}
}
