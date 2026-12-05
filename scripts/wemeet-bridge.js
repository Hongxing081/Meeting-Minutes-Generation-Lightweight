/* ============================================================
   腾讯会议扩展应用适配层
   - 在腾讯会议客户端内以「扩展应用（侧边栏）」加载时，window.wemeet 会被注入
   - 不在客户端内时全部降级为演示数据，不影响本地开发与预览
   官方 JSAPI：wemeet.meeting.getCurrMeetingInfo() → Promise<MeetingInfo>
   需要：企业自建应用鉴权 + 「获取会议信息」权限
   ============================================================ */
window.WemeetBridge = (function () {
  "use strict";

  function hasMeetingApi() {
    return !!(
      window.wemeet &&
      window.wemeet.meeting &&
      typeof window.wemeet.meeting.getCurrMeetingInfo === "function"
    );
  }

  var detected = hasMeetingApi();

  /** 切到侧边栏布局（宽高由客户端决定，页面需自适应） */
  function useSideBarLayout() {
    try {
      if (window.wemeet && window.wemeet.ui && window.wemeet.ui.changeWebAppPosition) {
        window.wemeet.ui.changeWebAppPosition({ position: "side_bar" });
        return true;
      }
    } catch (err) {
      /* 客户端不支持时静默降级 */
    }
    return false;
  }

  /**
   * 尝试接入客户端。
   * resolve 值：{ meetingSubject, meetingCode, meetingId, roleType, isInMeeting } 或 null
   */
  function enter() {
    useSideBarLayout();
    if (!detected) return Promise.resolve(null);

    var call;
    try {
      call = window.wemeet.meeting.getCurrMeetingInfo();
    } catch (err) {
      return Promise.resolve(null);
    }
    if (!call || typeof call.then !== "function") return Promise.resolve(null);

    return call.then(
      function (info) {
        if (!info || !info.isInMeeting) return null;
        return {
          meetingSubject: info.meetingSubject || "",
          meetingCode: info.meetingCode || "",
          meetingId: info.meetingId || "",
          roleType: info.roleType,
          isInMeeting: !!info.isInMeeting,
        };
      },
      function () {
        return null;
      }
    );
  }

  /** 参会者列表（可选能力，失败即返回空数组） */
  function participants() {
    try {
      var api = window.wemeet && window.wemeet.meeting && window.wemeet.meeting.getParticipants;
      if (typeof api !== "function") return Promise.resolve([]);
      var r = api();
      if (r && typeof r.then === "function") {
        return r.then(
          function (list) {
            return Array.isArray(list) ? list : [];
          },
          function () {
            return [];
          }
        );
      }
    } catch (err) {
      /* ignore */
    }
    return Promise.resolve([]);
  }

  return {
    detected: detected,
    enter: enter,
    participants: participants,
    useSideBarLayout: useSideBarLayout,
  };
})();
